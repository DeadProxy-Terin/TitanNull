#pragma once

// ==============================================================================
// TitanNull POSIX PTY Session Wrapper
// Encapsulates forkpty(), non-blocking descriptor I/O, terminal resizing, and
// zombie-free child process cleanup inside an RAII C++20 class.
// ==============================================================================

#include <cstddef>
#include <cstdint>
#include <string>
#include <sys/types.h>
#include <vector>

namespace titan {

class PtySession {
public:
    PtySession(uint16_t session_id, std::string shell_path, uint16_t cols, uint16_t rows);
    ~PtySession();

    // Non-copyable to guarantee unique ownership of the underlying file descriptor
    PtySession(const PtySession&) = delete;
    PtySession& operator=(const PtySession&) = delete;

    // Movable for clean storage in session containers
    PtySession(PtySession&& other) noexcept;
    PtySession& operator=(PtySession&& other) noexcept;

    // Fork child process inside a new pseudo-terminal and configure non-blocking I/O
    [[nodiscard]] bool start();

    // Write raw bytes (keystrokes/commands) into the PTY master descriptor
    [[nodiscard]] ssize_t write_input(const uint8_t* data, size_t len);

    // Drain currently available output bytes from the PTY without blocking
    [[nodiscard]] ssize_t read_output(std::vector<uint8_t>& out_buffer);

    // Update terminal window dimensions via ioctl(TIOCSWINSZ)
    bool resize(uint16_t cols, uint16_t rows);

    // Non-blocking check whether the child shell is still running
    bool is_alive();

    // Gracefully terminate the child process and close the master PTY descriptor
    void terminate();

    [[nodiscard]] uint16_t session_id() const noexcept { return session_id_; }
    [[nodiscard]] int master_fd() const noexcept { return master_fd_; }
    [[nodiscard]] pid_t pid() const noexcept { return child_pid_; }
    [[nodiscard]] int exit_code() const noexcept { return exit_code_; }

private:
    uint16_t session_id_;
    std::string shell_path_;
    uint16_t cols_;
    uint16_t rows_;

    int master_fd_ = -1;
    pid_t child_pid_ = -1;
    bool alive_ = false;
    int exit_code_ = 0;
};

} // namespace titan