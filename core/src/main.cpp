// ==============================================================================
// TitanNull Native Core Daemon Entry Point
// Parses CLI arguments, installs POSIX signal handlers, and starts the IPC server.
// ==============================================================================

#include "socket_server.hpp"
#include "titan_types.hpp"

#include <atomic>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <string>

namespace {

std::atomic<bool> g_running{true};

void handle_shutdown_signal(int /*signum*/) {
    g_running.store(false, std::memory_order_relaxed);
}

void install_signal_handlers() {
    struct sigaction sa {};
    sa.sa_handler = handle_shutdown_signal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;

    sigaction(SIGINT, &sa, nullptr);
    sigaction(SIGTERM, &sa, nullptr);

    // Ignore SIGPIPE so unexpected client disconnects never abort the daemon
    struct sigaction pipe_sa {};
    pipe_sa.sa_handler = SIG_IGN;
    sigemptyset(&pipe_sa.sa_mask);
    sigaction(SIGPIPE, &pipe_sa, nullptr);
}

void print_usage(const char* prog_name) {
    std::cout << "Usage: " << prog_name << " [--socket <unix_socket_path>]\n";
}

} // namespace

int main(int argc, char* argv[]) {
    std::string socket_path(titan::DEFAULT_SOCKET_PATH);

    for (int i = 1; i < argc; ++i) {
        std::string arg(argv[i]);
        if (arg == "--socket" && (i + 1) < argc) {
            socket_path = argv[++i];
        } else if (arg == "--help" || arg == "-h") {
            print_usage(argv[0]);
            return EXIT_SUCCESS;
        } else {
            std::cerr << "[TitanNull-Core] Unknown argument: " << arg << "\n";
            print_usage(argv[0]);
            return EXIT_FAILURE;
        }
    }

    install_signal_handlers();

    titan::SocketServer server(socket_path);
    if (!server.start()) {
        std::cerr << "[TitanNull-Core] Failed to initialize IPC server on: "
                  << socket_path << "\n";
        return EXIT_FAILURE;
    }

    std::cout << "[TitanNull-Core] Listening on Unix socket: " << socket_path << std::endl;
    server.run(g_running);

    std::cout << "[TitanNull-Core] Shutdown complete." << std::endl;
    return EXIT_SUCCESS;
}