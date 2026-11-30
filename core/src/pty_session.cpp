// ==============================================================================
// TitanNull POSIX PTY Session Implementation
// Handles pseudo-terminal allocation via forkpty(), bounded non-blocking
// stream I/O (preventing poll starvation), resizing, and zombie-free cleanup.
// ==============================================================================

#include "pty_session.hpp"
#include "titan_types.hpp"

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <pty.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>
#include <utility>

namespace titan {

namespace {

// Bound PTY reads per event-loop tick so high-throughput output (e.g. `yes`)
// cannot starve incoming PTY_INPUT frames such as Ctrl+C.
inline constexpr ssize_t MAX_PTY_READ_PER_TICK = 64 * 1024;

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

void reset_child_signals() {
    struct sigaction dfl_sa {};
    dfl_sa.sa_handler = SIG_DFL;
    sigemptyset(&dfl_sa.sa_mask);
    sigaction(SIGINT, &dfl_sa, nullptr);
    sigaction(SIGTERM, &dfl_sa, nullptr);
    sigaction(SIGPIPE, &dfl_sa, nullptr);
}

} // namespace

PtySession::PtySession(uint16_t session_id, std::string shell_path, uint16_t cols, uint16_t rows)
    : session_id_(session_id),
      shell_path_(shell_path.empty() ? std::string(DEFAULT_SHELL) : std::move(shell_path)),
      cols_(cols == 0 ? 80 : cols),
      rows_(rows == 0 ? 24 : rows) {}

PtySession::~PtySession() {
    terminate();
}

PtySession::PtySession(PtySession&& other) noexcept
    : session_id_(other.session_id_),
      shell_path_(std::move(other.shell_path_)),
      cols_(other.cols_),
      rows_(other.rows_),
      master_fd_(std::exchange(other.master_fd_, -1)),
      child_pid_(std::exchange(other.child_pid_, -1)),
      alive_(std::exchange(other.alive_, false)),
      exit_code_(other.exit_code_) {}

PtySession& PtySession::operator=(PtySession&& other) noexcept {
    if (this != &other) {
        terminate();
        session_id_ = other.session_id_;
        shell_path_ = std::move(other.shell_path_);
        cols_ = other.cols_;
        rows_ = other.rows_;
        master_fd_ = std::exchange(other.master_fd_, -1);
        child_pid_ = std::exchange(other.child_pid_, -1);
        alive_ = std::exchange(other.alive_, false);
        exit_code_ = other.exit_code_;
    }
    return *this;
}

bool PtySession::start() {
    if (alive_) {
        return true;
    }

    struct winsize ws {};
    ws.ws_col = cols_;
    ws.ws_row = rows_;

    int master = -1;
    pid_t pid = ::forkpty(&master, nullptr, nullptr, &ws);
    if (pid < 0) {
        return false;
    }

    if (pid == 0) {
        reset_child_signals();
        ::setenv("TERM", "xterm-256color", 1);
        ::setenv("COLORTERM", "truecolor", 1);

        char* argv[] = {const_cast<char*>(shell_path_.c_str()), nullptr};
        ::execvp(shell_path_.c_str(), argv);
        ::_exit(127);
    }

    if (!set_nonblocking_cloexec(master)) {
        ::close(master);
        ::kill(pid, SIGKILL);
        ::waitpid(pid, nullptr, 0);
        return false;
    }

    master_fd_ = master;
    child_pid_ = pid;
    alive_ = true;
    exit_code_ = 0;
    return true;
}

ssize_t PtySession::write_input(const uint8_t* data, size_t len) {
    if (master_fd_ < 0 || !alive_) {
        return -1;
    }
    if (len == 0 || data == nullptr) {
        return 0;
    }

    size_t total_written = 0;
    while (total_written < len) {
        ssize_t n = ::write(master_fd_, data + total_written, len - total_written);
        if (n > 0) {
            total_written += static_cast<size_t>(n);
            continue;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            break;
        }
        return -1;
    }
    return static_cast<ssize_t>(total_written);
}

ssize_t PtySession::read_output(std::vector<uint8_t>& out_buffer) {
    if (master_fd_ < 0) {
        return -1;
    }

    uint8_t chunk[PTY_READ_CHUNK_SIZE];
    ssize_t total_read = 0;

    while (total_read < MAX_PTY_READ_PER_TICK) {
        ssize_t n = ::read(master_fd_, chunk, sizeof(chunk));
        if (n > 0) {
            out_buffer.insert(out_buffer.end(), chunk, chunk + n);
            total_read += n;
            continue;
        }
        if (n == 0) {
            break;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            break;
        }
        if (errno == EIO) {
            break;
        }
        return -1;
    }

    return total_read;
}

bool PtySession::resize(uint16_t cols, uint16_t rows) {
    if (master_fd_ < 0) {
        return false;
    }
    cols_ = (cols == 0) ? 1 : cols;
    rows_ = (rows == 0) ? 1 : rows;

    struct winsize ws {};
    ws.ws_col = cols_;
    ws.ws_row = rows_;
    return ::ioctl(master_fd_, TIOCSWINSZ, &ws) == 0;
}

bool PtySession::is_alive() {
    if (!alive_ || child_pid_ <= 0) {
        return false;
    }

    int status = 0;
    pid_t res = ::waitpid(child_pid_, &status, WNOHANG);
    if (res == 0) {
        return true;
    }

    if (res == child_pid_) {
        if (WIFEXITED(status)) {
            exit_code_ = WEXITSTATUS(status);
        } else if (WIFSIGNALED(status)) {
            exit_code_ = 128 + WTERMSIG(status);
        }
    }

    alive_ = false;
    child_pid_ = -1;
    return false;
}

void PtySession::terminate() {
    if (master_fd_ >= 0) {
        ::close(master_fd_);
        master_fd_ = -1;
    }

    if (child_pid_ > 0) {
        int status = 0;
        if (::waitpid(child_pid_, &status, WNOHANG) == 0) {
            ::kill(child_pid_, SIGTERM);

            for (int attempt = 0; attempt < 10; ++attempt) {
                ::usleep(5000);
                if (::waitpid(child_pid_, &status, WNOHANG) != 0) {
                    child_pid_ = -1;
                    break;
                }
            }

            if (child_pid_ > 0) {
                ::kill(child_pid_, SIGKILL);
                ::waitpid(child_pid_, &status, 0);
            }
        }
        child_pid_ = -1;
    }

    alive_ = false;
}

} // namespace titan