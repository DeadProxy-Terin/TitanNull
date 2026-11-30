// ==============================================================================
// TitanNull Unix Domain Socket IPC Server Implementation
// Multiplexes IPC connections and active PTY file descriptors via poll().
// ==============================================================================

#include "socket_server.hpp"

#include <algorithm>
#include <arpa/inet.h>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <utility>

namespace titan {

namespace {

bool set_nonblocking_cloexec(int fd) {
    int flags = ::fcntl(fd, F_GETFL, 0);
    if (flags < 0) {
        return false;
    }
    if (::fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {
        return false;
    }
    int fd_flags = ::fcntl(fd, F_GETFD, 0);
    if (fd_flags >= 0) {
        ::fcntl(fd, F_SETFD, fd_flags | FD_CLOEXEC);
    }
    return true;
}

// Reliably write an entire buffer to a non-blocking socket using short poll waits
bool write_all(int fd, const uint8_t* data, size_t len) {
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = ::write(fd, data + sent, len - sent);
        if (n > 0) {
            sent += static_cast<size_t>(n);
            continue;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            struct pollfd pfd { fd, POLLOUT, 0 };
            if (::poll(&pfd, 1, 200) <= 0) {
                return false;
            }
            continue;
        }
        return false;
    }
    return true;
}

} // namespace

SocketServer::SocketServer(std::string socket_path)
    : socket_path_(std::move(socket_path)) {}

SocketServer::~SocketServer() {
    stop();
}

bool SocketServer::start() {
    struct sockaddr_un addr {};
    if (socket_path_.size() >= sizeof(addr.sun_path)) {
        std::cerr << "[TitanNull-Core] Socket path exceeds UNIX limit.\n";
        return false;
    }

    // Remove stale socket file from any previous crash
    ::unlink(socket_path_.c_str());

    listen_fd_ = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (listen_fd_ < 0) {
        return false;
    }

    if (!set_nonblocking_cloexec(listen_fd_)) {
        stop();
        return false;
    }

    addr.sun_family = AF_UNIX;
    std::memcpy(addr.sun_path, socket_path_.c_str(), socket_path_.size() + 1);

    if (::bind(listen_fd_, reinterpret_cast<struct sockaddr*>(&addr), sizeof(addr)) < 0) {
        stop();
        return false;
    }

    // Restrict socket access exclusively to the current user
    ::chmod(socket_path_.c_str(), 0600);

    if (::listen(listen_fd_, 16) < 0) {
        stop();
        return false;
    }

    return true;
}

void SocketServer::run(const std::atomic<bool>& running) {
    while (running.load(std::memory_order_relaxed)) {
        std::vector<struct pollfd> fds;
        std::vector<int> polled_clients;
        std::vector<uint16_t> polled_sessions;

        fds.reserve(1 + clients_.size() + sessions_.size());
        fds.push_back({listen_fd_, POLLIN, 0});

        for (const auto& client : clients_) {
            fds.push_back({client.fd, POLLIN, 0});
            polled_clients.push_back(client.fd);
        }

        for (const auto& [sid, session] : sessions_) {
            if (session && session->master_fd() >= 0) {
                fds.push_back({session->master_fd(), POLLIN, 0});
                polled_sessions.push_back(sid);
            }
        }

        int ready = ::poll(fds.data(), static_cast<nfds_t>(fds.size()), 50);
        if (ready < 0) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }

        if (ready > 0) {
            // 1. Accept incoming IPC client connections
            if ((fds[0].revents & POLLIN) != 0) {
                accept_client();
            }

            // 2. Process incoming IPC frames from connected clients
            const size_t client_offset = 1;
            for (size_t i = 0; i < polled_clients.size(); ++i) {
                short revents = fds[client_offset + i].revents;
                int cfd = polled_clients[i];

                if ((revents & POLLIN) != 0) {
                    handle_client_read(cfd);
                } else if ((revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                    close_client(cfd);
                }
            }

            // 3. Drain PTY output streams and forward to clients
            const size_t pty_offset = client_offset + polled_clients.size();
            for (size_t j = 0; j < polled_sessions.size(); ++j) {
                short revents = fds[pty_offset + j].revents;
                if ((revents & (POLLIN | POLLHUP | POLLERR)) != 0) {
                    handle_pty_output(polled_sessions[j]);
                }
            }
        }

        cleanup_dead_sessions();
    }

    stop();
}

void SocketServer::stop() {
    sessions_.clear();

    for (const auto& client : clients_) {
        if (client.fd >= 0) {
            ::close(client.fd);
        }
    }
    clients_.clear();

    if (listen_fd_ >= 0) {
        ::close(listen_fd_);
        listen_fd_ = -1;
    }

    if (!socket_path_.empty()) {
        ::unlink(socket_path_.c_str());
    }
}

void SocketServer::accept_client() {
    while (true) {
        int cfd = ::accept(listen_fd_, nullptr, nullptr);
        if (cfd < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                break;
            }
            if (errno == EINTR) {
                continue;
            }
            break;
        }

        if (!set_nonblocking_cloexec(cfd)) {
            ::close(cfd);
            continue;
        }

        clients_.push_back(ClientConnection{cfd, {}});
    }
}

void SocketServer::handle_client_read(int client_fd) {
    auto find_client = [this, client_fd]() -> ClientConnection* {
        for (auto& c : clients_) {
            if (c.fd == client_fd) {
                return &c;
            }
        }
        return nullptr;
    };

    ClientConnection* client = find_client();
    if (client == nullptr) {
        return;
    }

    uint8_t temp[4096];
    bool peer_closed = false;

    while (true) {
        ssize_t n = ::read(client_fd, temp, sizeof(temp));
        if (n > 0) {
            client->rx_buffer.insert(client->rx_buffer.end(), temp, temp + n);
            if (client->rx_buffer.size() > (MAX_FRAME_PAYLOAD + sizeof(FrameHeader)) * 2U) {
                send_error(client_fd, 0, "IPC receive buffer overflow");
                close_client(client_fd);
                return;
            }
            continue;
        }
        if (n == 0) {
            peer_closed = true;
            break;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            break;
        }
        close_client(client_fd);
        return;
    }

    // Parse all complete frames currently buffered
    while (client->rx_buffer.size() >= sizeof(FrameHeader)) {
        FrameHeader wire_hdr {};
        std::memcpy(&wire_hdr, client->rx_buffer.data(), sizeof(FrameHeader));

        FrameHeader host_hdr {};
        host_hdr.opcode = wire_hdr.opcode;
        host_hdr.flags = wire_hdr.flags;
        host_hdr.session_id = ntohs(wire_hdr.session_id);
        host_hdr.payload_len = ntohl(wire_hdr.payload_len);

        if (host_hdr.payload_len > MAX_FRAME_PAYLOAD) {
            send_error(client_fd, host_hdr.session_id, "Frame payload exceeds MAX_FRAME_PAYLOAD");
            close_client(client_fd);
            return;
        }

        const size_t total_frame_len = sizeof(FrameHeader) + host_hdr.payload_len;
        if (client->rx_buffer.size() < total_frame_len) {
            break;
        }

        const uint8_t* payload_ptr = (host_hdr.payload_len > 0)
            ? (client->rx_buffer.data() + sizeof(FrameHeader))
            : nullptr;

        process_frame(*client, host_hdr, payload_ptr);

        // Re-verify client pointer in case frame handling closed it
        client = find_client();
        if (client == nullptr) {
            return;
        }
        client->rx_buffer.erase(
            client->rx_buffer.begin(),
            client->rx_buffer.begin() + static_cast<std::ptrdiff_t>(total_frame_len)
        );
    }

    if (peer_closed) {
        close_client(client_fd);
    }
}

void SocketServer::process_frame(ClientConnection& client, const FrameHeader& hdr, const uint8_t* payload) {
    const auto op = static_cast<Opcode>(hdr.opcode);

    switch (op) {
        case Opcode::PING: {
            send_frame(client.fd, Opcode::PONG, hdr.session_id, payload, hdr.payload_len);
            break;
        }

        case Opcode::SPAWN_PTY: {
            uint16_t cols = 80;
            uint16_t rows = 24;
            std::string shell;

            // Optional payload: [ResizePayload (4 bytes)] + [UTF-8 shell path]
            if (hdr.payload_len >= sizeof(ResizePayload) && payload != nullptr) {
                ResizePayload rp {};
                std::memcpy(&rp, payload, sizeof(ResizePayload));
                cols = ntohs(rp.cols);
                rows = ntohs(rp.rows);

                if (hdr.payload_len > sizeof(ResizePayload)) {
                    shell.assign(
                        reinterpret_cast<const char*>(payload + sizeof(ResizePayload)),
                        hdr.payload_len - sizeof(ResizePayload)
                    );
                }
            }

            if (shell.empty()) {
                const char* env_shell = std::getenv("SHELL");
                shell = (env_shell != nullptr && env_shell[0] != '\0')
                    ? std::string(env_shell)
                    : std::string(DEFAULT_SHELL);
            }

            // Allocate a non-zero session ID not currently in use
            uint16_t sid = 0;
            for (uint32_t attempts = 0; attempts < 65535U; ++attempts) {
                if (next_session_id_ == 0) {
                    next_session_id_ = 1;
                }
                uint16_t candidate = next_session_id_++;
                if (sessions_.find(candidate) == sessions_.end()) {
                    sid = candidate;
                    break;
                }
            }

            if (sid == 0) {
                send_error(client.fd, 0, "No available PTY session slots");
                return;
            }

            auto session = std::make_unique<PtySession>(sid, std::move(shell), cols, rows);
            if (!session->start()) {
                send_error(client.fd, 0, "Failed to fork PTY session");
                return;
            }

            std::string pid_str = std::to_string(session->pid());
            sessions_.emplace(sid, std::move(session));
            send_frame(
                client.fd,
                Opcode::PTY_SPAWNED,
                sid,
                pid_str.data(),
                static_cast<uint32_t>(pid_str.size())
            );
            break;
        }

        case Opcode::PTY_INPUT: {
            auto it = sessions_.find(hdr.session_id);
            if (it == sessions_.end()) {
                send_error(client.fd, hdr.session_id, "Unknown PTY session ID");
                return;
            }
            if (it->second->write_input(payload, hdr.payload_len) < 0) {
                send_error(client.fd, hdr.session_id, "Failed writing input to PTY");
            }
            break;
        }

        case Opcode::PTY_RESIZE: {
            if (hdr.payload_len != sizeof(ResizePayload) || payload == nullptr) {
                send_error(client.fd, hdr.session_id, "Invalid PTY_RESIZE payload size");
                return;
            }
            auto it = sessions_.find(hdr.session_id);
            if (it == sessions_.end()) {
                send_error(client.fd, hdr.session_id, "Unknown PTY session ID");
                return;
            }
            ResizePayload rp {};
            std::memcpy(&rp, payload, sizeof(ResizePayload));
            it->second->resize(ntohs(rp.cols), ntohs(rp.rows));
            break;
        }

        case Opcode::PTY_CLOSE: {
            auto it = sessions_.find(hdr.session_id);
            if (it == sessions_.end()) {
                send_error(client.fd, hdr.session_id, "Unknown PTY session ID");
                return;
            }
            it->second->terminate();
            std::string code_str = std::to_string(it->second->exit_code());
            sessions_.erase(it);
            broadcast_frame(
                Opcode::PTY_CLOSE,
                hdr.session_id,
                code_str.data(),
                static_cast<uint32_t>(code_str.size())
            );
            break;
        }

        default:
            send_error(client.fd, hdr.session_id, "Unsupported IPC opcode");
            break;
    }
}

void SocketServer::handle_pty_output(uint16_t session_id) {
    auto it = sessions_.find(session_id);
    if (it == sessions_.end()) {
        return;
    }

    std::vector<uint8_t> out_bytes;
    ssize_t n = it->second->read_output(out_bytes);
    if (n > 0 && !out_bytes.empty()) {
        // Chunk large bursts so every IPC frame stays within MAX_FRAME_PAYLOAD
        size_t offset = 0;
        while (offset < out_bytes.size()) {
            size_t chunk_len = std::min<size_t>(MAX_FRAME_PAYLOAD, out_bytes.size() - offset);
            broadcast_frame(
                Opcode::PTY_OUTPUT,
                session_id,
                out_bytes.data() + offset,
                static_cast<uint32_t>(chunk_len)
            );
            offset += chunk_len;
        }
    }
}

void SocketServer::cleanup_dead_sessions() {
    for (auto it = sessions_.begin(); it != sessions_.end();) {
        if (!it->second->is_alive()) {
            // Drain any remaining buffered output before broadcasting session closure
            handle_pty_output(it->first);
            std::string code_str = std::to_string(it->second->exit_code());
            uint16_t sid = it->first;
            it = sessions_.erase(it);
            broadcast_frame(
                Opcode::PTY_CLOSE,
                sid,
                code_str.data(),
                static_cast<uint32_t>(code_str.size())
            );
        } else {
            ++it;
        }
    }
}

bool SocketServer::send_frame(int fd, Opcode op, uint16_t session_id, const void* data, uint32_t len) {
    FrameHeader wire_hdr {};
    wire_hdr.opcode = static_cast<uint8_t>(op);
    wire_hdr.flags = 0;
    wire_hdr.session_id = htons(session_id);
    wire_hdr.payload_len = htonl(len);

    if (!write_all(fd, reinterpret_cast<const uint8_t*>(&wire_hdr), sizeof(wire_hdr))) {
        return false;
    }
    if (len > 0 && data != nullptr) {
        return write_all(fd, static_cast<const uint8_t*>(data), len);
    }
    return true;
}

void SocketServer::send_error(int fd, uint16_t session_id, std::string_view message) {
    send_frame(fd, Opcode::ERROR, session_id, message.data(), static_cast<uint32_t>(message.size()));
}

void SocketServer::broadcast_frame(Opcode op, uint16_t session_id, const void* data, uint32_t len) {
    std::vector<int> broken_fds;
    for (const auto& client : clients_) {
        if (!send_frame(client.fd, op, session_id, data, len)) {
            broken_fds.push_back(client.fd);
        }
    }
    for (int bfd : broken_fds) {
        close_client(bfd);
    }
}

void SocketServer::close_client(int fd) {
    for (auto it = clients_.begin(); it != clients_.end(); ++it) {
        if (it->fd == fd) {
            if (it->fd >= 0) {
                ::close(it->fd);
            }
            clients_.erase(it);
            return;
        }
    }
}

} // namespace titan