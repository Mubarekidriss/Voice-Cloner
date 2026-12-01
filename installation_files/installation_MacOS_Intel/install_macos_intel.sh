#!/bin/bash
set -euo pipefail

# Voice Cloner setup for Intel-based macOS Macs (x86_64).
# Place beside local_worker.py and requirements-worker.txt, then run:
#   bash install_macos_intel.sh
#
# No Python installation is required. A compatible native x86_64 Python 3.11 is reused;
# otherwise the installer downloads a private CPython 3.11 runtime into this folder.
# This installer uses CPU PyTorch; Intel macOS does not use Apple's MPS backend.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQUIREMENTS_FILE="$PROJECT_DIR/requirements-worker.txt"
AGENT_FILE="$PROJECT_DIR/local_worker.py"
VENV_DIR="$PROJECT_DIR/.venv-macos-intel"

fail() {
    echo "ERROR: $1" >&2
    exit 1
}

[[ "$(uname -s)" == "Darwin" ]] || fail "This installer is for macOS only."
[[ "$(uname -m)" == "x86_64" ]] || fail "This installer requires an Intel Mac running a native x86_64 Terminal session."
[[ -f "$AGENT_FILE" ]] || fail "local_worker.py was not found beside this installer."
[[ -f "$REQUIREMENTS_FILE" ]] || fail "requirements-worker.txt was not found beside this installer."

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

cd "$PROJECT_DIR"
VENV_PYTHON="$VENV_DIR/bin/python"
if [[ -x "$VENV_PYTHON" ]] && "$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "x86_64"' >/dev/null 2>&1; then
    echo "Reusing compatible virtual environment: $VENV_DIR"
else
    if [[ -e "$VENV_DIR" ]]; then
        echo "Removing an incompatible existing virtual environment..."
        rm -rf "$VENV_DIR"
    fi
    echo "Checking for native x86_64 Python 3.11; downloading a private copy only if unavailable..."
    "$UV_BIN" venv --python 3.11 --seed "$VENV_DIR"
fi
"$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "x86_64"' || fail "The Intel Mac environment must use native x86_64 Python 3.11."
TEMP_REQUIREMENTS="$(mktemp)"
trap 'rm -f "$TEMP_REQUIREMENTS"' EXIT

# PyTorch 2.2.2 is the Intel macOS x86_64 wheel used by this installer.
# Coqui supports PyTorch 2.2+; TorchCodec is only needed at PyTorch 2.9+.
grep -Ev '^[[:space:]]*(torch|torchaudio|torchvision|torchcodec)([[:space:]]*(===|==|~=|!=|<=|>=|<|>)|[[:space:]]*$)' "$REQUIREMENTS_FILE" > "$TEMP_REQUIREMENTS"

"$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel
"$VENV_PYTHON" -m pip install "torch==2.2.2" "torchaudio==2.2.2"
"$VENV_PYTHON" -m pip install -r "$TEMP_REQUIREMENTS"

"$VENV_PYTHON" - <<'PY'
import platform
import torch
import torchaudio
from TTS.api import TTS

print("\nInstallation verification")
print("Python architecture:", platform.machine())
print("PyTorch:", torch.__version__)
print("torchaudio:", torchaudio.__version__)
print("MPS available:", hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
print("CUDA available:", torch.cuda.is_available())
print("This Intel Mac installation uses CPU inference.")
print("Coqui TTS import successful.")
PY

"$VENV_PYTHON" -m pip check
"$VENV_PYTHON" "$AGENT_FILE" --help

echo
echo "Intel Mac Worker Agent installation completed."
echo "Environment: $VENV_DIR"
echo "Start the Worker Agent (the first run asks for the website URL and pairing code):"
echo "  \"$VENV_PYTHON\" local_worker.py"
echo "The downloaded Python runtime and uv bootstrap are stored locally in .python and .worker-tools."
echo
echo "XTTS model files will be downloaded the first time the Agent receives a job."