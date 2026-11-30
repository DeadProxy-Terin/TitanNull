#pragma once

// ==============================================================================
// TitanNull Core Protocol Types & Constants
// Defines the zero-dependency, null-byte-safe IPC framing protocol shared
// between the Clang C++20 native daemon and the Python orchestrator.
// ==============================================================================

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace titan {

// Default local Unix domain socket path for C++ <-> Python IPC
inline constexpr std::string_view DEFAULT_SOCKET_PATH = "/tmp/titannull_core.sock";

// Default shell fallback when $SHELL is unset
inline constexpr std::string_view DEFAULT_SHELL = "/bin/bash";

// Maximum payload allowed in a single IPC frame (1 MiB) to prevent memory abuse
inline constexpr uint32_t MAX_FRAME_PAYLOAD = 1024U * 1024U;

// Default read chunk size for PTY output polling
inline constexpr size_t PTY_READ_CHUNK_SIZE = 8192U;

// IPC operation codes exchanged over the Unix domain socket
enum class Opcode : uint8_t {
    SPAWN_PTY   = 0x01, // Client -> Core: request a new interactive PTY session
    PTY_SPAWNED = 0x02, // Core -> Client: returns allocated session_id & child PID
    PTY_INPUT   = 0x03, // Client -> Core: raw stdin bytes for a PTY session
    PTY_OUTPUT  = 0x04, // Core -> Client: raw stdout/stderr bytes from a PTY session
    PTY_RESIZE  = 0x05, // Client -> Core: terminal window resize dimensions
    PTY_CLOSE   = 0x06, // Bidirectional: terminate session or notify child exit
    PING        = 0x07, // Client -> Core: liveness probe
    PONG        = 0x08, // Core -> Client: liveness response
    ERROR       = 0xFF  // Core -> Client: UTF-8 error message string
};

// Fixed 8-byte binary frame header (all multi-byte fields use network byte order)
#pragma pack(push, 1)
struct FrameHeader {
    uint8_t  opcode;      // Cast to titan::Opcode
    uint8_t  flags;       // Reserved for future stream/compression flags
    uint16_t session_id;  // Logical PTY session ID (0 for global control frames)
    uint32_t payload_len; // Exact byte count of payload immediately following
};

// Fixed 4-byte payload used by Opcode::PTY_RESIZE (network byte order)
struct ResizePayload {
    uint16_t cols;
    uint16_t rows;
};
#pragma pack(pop)

static_assert(sizeof(FrameHeader) == 8, "FrameHeader must remain exactly 8 bytes");
static_assert(sizeof(ResizePayload) == 4, "ResizePayload must remain exactly 4 bytes");

} // namespace titan