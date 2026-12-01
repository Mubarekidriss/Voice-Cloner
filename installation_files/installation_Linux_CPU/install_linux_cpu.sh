#!/usr/bin/env bash
set -euo pipefail

# Voice Cloner Worker Agent - Linux x86_64 CPU installer.
# Place beside local_worker.py and requirements-worker.txt, then run:
#   bash install_linux_cpu.sh
# No Python installation is required. The installer reuses compatible Python 3.11
# or downloads a private CPython 3.11 runtime into this folder. Requires glibc Linux.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQUIREMENTS_FILE="$PROJECT_DIR/requirements-worker.txt"
AGENT_FILE="$PROJECT_DIR/local_worker.py"
VENV_DIR="$PROJECT_DIR/.venv-worker-linux"

fail() {
    echo "ERROR: $1" >&2
    exit 1
}

[[ "$(uname -s)" == "Linux" ]] || fail "This installer is for Linux only."
[[ "$(uname -m)" == "x86_64" ]] || fail "This installer currently supports x86_64 Linux."
[[ -f "$REQUIREMENTS_FILE" ]] || fail "requirements-worker.txt was not found beside this installer."
[[ -f "$AGENT_FILE" ]] || fail "local_worker.py was not found beside this installer."

TOOLS_DIR="$PROJECT_DIR/.worker-tools"
UV_BIN="$TOOLS_DIR/uv"
mkdir -p "$TOOLS_DIR"

if [[ ! -x "$UV_BIN" ]]; then
    echo "Downloading the uv installer (no Python installation is required)..."
    if command -v curl >/dev/null 2>&1; then
        if ! curl -fLsS https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$TOOLS_DIR" UV_NO_MODIFY_PATH=1 sh; then
            fail "Could not install uv. Check the Internet connection and retry."
        fi
    elif command -v wget >/dev/null 2>&1; then
        if ! wget -qO- https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$TOOLS_DIR" UV_NO_MODIFY_PATH=1 sh; then
            fail "Could not install uv. Check the Internet connection and retry."
        fi
    else
        fail "Neither curl nor wget is installed; one is required to download the Worker Agent installer."
    fi
fi
[[ -x "$UV_BIN" ]] || fail "uv was not installed at $UV_BIN."

# Keep any downloaded CPython runtime inside this extracted Worker Agent folder.
# uv reuses a compatible system Python and downloads the requested version only when needed.
export UV_PYTHON_INSTALL_DIR="$PROJECT_DIR/.python"

# PyTorch's Linux wheels target glibc; Alpine/musl is not supported by this package.
if [[ -f /etc/alpine-release ]]; then
    fail "Alpine Linux (musl) is not supported by this PyTorch CPU package. Use a glibc-based distribution."
fi

cd "$PROJECT_DIR"
VENV_PYTHON="$VENV_DIR/bin/python"
if [[ -x "$VENV_PYTHON" ]] && "$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "x86_64"' >/dev/null 2>&1; then
    echo "Reusing compatible virtual environment: $VENV_DIR"
else
    if [[ -e "$VENV_DIR" ]]; then
        echo "Removing an incompatible existing virtual environment..."
        rm -rf "$VENV_DIR"
    fi
    echo "Checking for x86_64 Python 3.11; downloading a private copy only if unavailable..."
    "$UV_BIN" venv --python 3.11 --seed "$VENV_DIR"
fi
"$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "x86_64"' || fail "The Linux environment must use x86_64 Python 3.11."

"$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel
"$VENV_PYTHON" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 torchaudio==2.8.0
"$VENV_PYTHON" -m pip install -r "$REQUIREMENTS_FILE"

"$VENV_PYTHON" - <<'PY'
import platform, torch, torchaudio
from TTS.api import TTS
from modules.tts_engine import load_tts
print("Python:", platform.python_version(), platform.machine())
print("PyTorch:", torch.__version__, "torchaudio:", torchaudio.__version__)
print("Coqui TTS import successful.")
PY

"$VENV_PYTHON" -m pip check
"$VENV_PYTHON" "$AGENT_FILE" --help

echo
echo "Linux CPU Worker Agent installation completed."
echo "Environment: $VENV_DIR"
echo "Start the Agent (the first run asks for the website URL and pairing code):"
echo "  \"$VENV_PYTHON\" local_worker.py"
echo "The downloaded Python runtime and uv bootstrap are stored locally in .python and .worker-tools."
echo "XTTS model files download the first time the Agent receives a job."