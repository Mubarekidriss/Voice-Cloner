#!/bin/bash
set -euo pipefail

# Voice Cloner setup for macOS on Apple Silicon (M1/M2/M3/M4).
# Place beside local_worker.py and requirements-worker.txt, then run:
#   bash install_macos_apple_silicon.sh
#
# No Python installation is required. A compatible native arm64 Python 3.11 is reused;
# otherwise the installer downloads a private CPython 3.11 runtime into this folder.
# macOS 12.3 or later is recommended for MPS acceleration.
# PyTorch 2.8.0 provides the Apple MPS backend. If MPS is unavailable,
# XTTS can still run on CPU, although generation will be slower.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQUIREMENTS_FILE="$PROJECT_DIR/requirements-worker.txt"
AGENT_FILE="$PROJECT_DIR/local_worker.py"
VENV_DIR="$PROJECT_DIR/.venv-macos-apple-silicon"

fail() {
    echo "ERROR: $1" >&2
    exit 1
}

[[ "$(uname -s)" == "Darwin" ]] || fail "This installer is for macOS only."
[[ "$(uname -m)" == "arm64" ]] || fail "This installer requires an Apple Silicon Mac and a native arm64 Terminal session (not Rosetta)."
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
if [[ -x "$VENV_PYTHON" ]] && "$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "arm64"' >/dev/null 2>&1; then
    echo "Reusing compatible virtual environment: $VENV_DIR"
else
    if [[ -e "$VENV_DIR" ]]; then
        echo "Removing an incompatible existing virtual environment..."
        rm -rf "$VENV_DIR"
    fi
    echo "Checking for native arm64 Python 3.11; downloading a private copy only if unavailable..."
    "$UV_BIN" venv --python 3.11 --seed "$VENV_DIR"
fi
"$VENV_PYTHON" -c 'import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine() == "arm64"' || fail "The Apple Silicon environment must use native arm64 Python 3.11."
TEMP_REQUIREMENTS="$(mktemp)"
trap 'rm -f "$TEMP_REQUIREMENTS"' EXIT

# The installer owns platform-specific PyTorch. TorchCodec is unnecessary
# here because Coqui requires it only with PyTorch 2.9 and newer.
grep -Ev '^[[:space:]]*(torch|torchaudio|torchvision|torchcodec)([[:space:]]*(===|==|~=|!=|<=|>=|<|>)|[[:space:]]*$)' "$REQUIREMENTS_FILE" > "$TEMP_REQUIREMENTS"

"$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel
"$VENV_PYTHON" -m pip install "torch==2.8.0" "torchaudio==2.8.0"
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
print("MPS built:", torch.backends.mps.is_built())
print("MPS available:", torch.backends.mps.is_available())
if torch.backends.mps.is_available():
    print("Apple GPU acceleration is available to PyTorch.")
else:
    print("WARNING: MPS is unavailable; XTTS will need to use CPU.")
print("Coqui TTS import successful.")
PY

"$VENV_PYTHON" -m pip check
"$VENV_PYTHON" "$AGENT_FILE" --help

echo
echo "Apple Silicon Worker Agent installation completed."
echo "Environment: $VENV_DIR"
echo "Start the Worker Agent (the first run asks for the website URL and pairing code):"
echo "  \"$VENV_PYTHON\" local_worker.py"
echo "The downloaded Python runtime and uv bootstrap are stored locally in .python and .worker-tools."
echo
echo "XTTS model files will be downloaded the first time the Agent receives a job."