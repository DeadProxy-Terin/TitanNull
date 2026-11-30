#pragma once

// ==============================================================================
// TitanNull Local Unix Domain Socket Server
// Multiplexes IPC control connections and live PTY streams using POSIX poll().
// ==============================================================================

#include "pty_session.hpp"
#include "titan_types.hpp"

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace titan {

class SocketServer {
public:
    explicit SocketServer(std::string socket_path);
    ~SocketServer();

    SocketServer(const SocketServer&) = delete;
    SocketServer& operator=(const SocketServer&) = delete;

    // Bind and listen on the Unix domain socket with restrictive (0600) permissions
    [[nodiscard]] bool start();

    // Enter the main poll() event loop until `running` becomes false
    void run(const std::atomic<bool>& running);

    // Shut down all active PTY sessions, clients, and unlink the socket file
    void stop();

private:
    struct ClientConnection {
        int fd = -1;
        std::vector<uint8_t> rx_buffer;
    };

    void accept_client();
    void handle_client_read(int client_fd);
    void process_frame(ClientConnection& client, const FrameHeader& hdr, const uint8_t* payload);
    void handle_pty_output(uint16_t session_id);
    void cleanup_dead_sessions();

    bool send_frame(int fd, Opcode op, uint16_t session_id, const void* data, uint32_t len);
    void send_error(int fd, uint16_t session_id, std::string_view message);
    void broadcast_frame(Opcode op, uint16_t session_id, const void* data, uint32_t len);
    void close_client(int fd);

    std::string socket_path_;
    int listen_fd_ = -1;
    uint16_t next_session_id_ = 1;

    std::vector<ClientConnection> clients_;
    std::unordered_map<uint16_t, std::unique_ptr<PtySession>> sessions_;
};

} // namespace titan