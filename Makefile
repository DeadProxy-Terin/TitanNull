# ==============================================================================
# TitanNull Build & Orchestration Makefile
# Compiles the Clang C++20 native core and manages runtime & vendor assets.
# ==============================================================================

CXX      := clang++
CXXFLAGS := -std=c++20 -Wall -Wextra -Wpedantic -O2 -Icore/include
LDFLAGS  := -lutil -lpthread

SRC_DIR  := core/src
OBJ_DIR  := build/obj
BIN_DIR  := bin
TARGET   := $(BIN_DIR)/titannull-core

SRCS     := $(wildcard $(SRC_DIR)/*.cpp)
OBJS     := $(patsubst $(SRC_DIR)/%.cpp,$(OBJ_DIR)/%.o,$(SRCS))

PYTHON   := $(if $(wildcard .venv/bin/python3),.venv/bin/python3,python3)
VENDOR_DIR := web/vendor/xterm

.PHONY: all core vendor run clean check-env

all: core

core: $(TARGET)

$(TARGET): $(OBJS)
	@mkdir -p $(BIN_DIR)
	$(CXX) $(OBJS) -o $@ $(LDFLAGS)
	@echo "[TitanNull] Built native core -> $@"

$(OBJ_DIR)/%.o: $(SRC_DIR)/%.cpp
	@mkdir -p $(OBJ_DIR)
	$(CXX) $(CXXFLAGS) -c $< -o $@

# Download pre-built xterm.js UMD assets locally so TitanNull runs 100% offline
vendor:
	@mkdir -p $(VENDOR_DIR)
	curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/css/xterm.min.css -o $(VENDOR_DIR)/xterm.min.css
	curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/lib/xterm.min.js -o $(VENDOR_DIR)/xterm.min.js
	curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0/lib/addon-fit.min.js -o $(VENDOR_DIR)/addon-fit.min.js
	@echo "[TitanNull] Vendored xterm.js assets -> $(VENDOR_DIR)"

check-env:
	@command -v $(CXX) >/dev/null 2>&1 || { echo "Error: clang++ is required."; exit 1; }
	@command -v $(PYTHON) >/dev/null 2>&1 || { echo "Error: python3 is required."; exit 1; }
	@echo "[TitanNull] Environment OK (clang++ and python3 detected)."

run: core
	$(PYTHON) -m engine.server

clean:
	rm -rf build $(BIN_DIR) _bus
	@echo "[TitanNull] Cleaned build artifacts."