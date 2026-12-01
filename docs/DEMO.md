# Demo Guide - Voice Cloner (FP iteration checkpoint)

## What the demo shows

1. Record (or upload) a 6-30 second voice sample of your own voice and convert it to WAV.
2. Type a sentence or two into the text box and pick a language.
3. Tick the consent box, then Generate speech - the app returns two audio players side by side:
   - Baseline voice (XTTS default speaker, no sample needed)
   - Cloned voice (XTTS v2, copies the sample voice)

## Running it locally

Each downloadable platform package contains the common runtime files below, plus exactly one platform installer:

```text
local_worker.py
config.py
requirements-worker.txt
modules/
    __init__.py
    tts_engine.py
    worker_protocol.py
```

Add one matching installer:

| Download package | Installer |
| --- | --- |
| Windows x64, CPU | `install_cpu_python311.ps1` |
| Windows x64, AMD Radeon / ROCm | `install_amd_rocm_python312.ps1` |
| macOS Apple Silicon (arm64) | `install_macos_apple_silicon.sh` |
| macOS Intel (x86_64) | `install_macos_intel.sh` |
| Linux x86_64, CPU | `install_linux_cpu.sh` |

## Installation

For Windows CPU:
```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_cpu_python311.ps1
.\.venv-worker-cpu\Scripts\python.exe .\local_worker.py
```
For Windows AMD:
```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_amd_rocm_python312.ps1
.\.venv-amd\Scripts\python.exe .\local_worker.py
```
For macOS and Linux, users execute the corresponding Bash installer:
```
bash ./install_macos_apple_silicon.sh
.venv-macos-apple-silicon/bin/python" local_worker.py
```

```
bash ./install_macos_intel.sh
.venv-macos-intel/bin/python" local_worker.py
```

```
bash ./install_linux_cpu.sh
.venv-worker-linux/bin/python" local_worker.py
```

## User workflow

1. Sign in to the Voice Cloner website.
2. Download and extract the Worker Agent package that matches the computer's operating system and processor.
3. Run that package's installer script. The script creates a local virtual environment and installs the platform-specific PyTorch build plus `requirements-worker.txt`.
4. In the website's **Connect your Worker Agent** panel, choose **Generate pairing code**.
5. Start `local_worker.py` from the extracted package and enter the website URL and the one-time pairing code when prompted.
6. Keep the Agent running while submitting generations on the website. The Agent saves a separate device credential in the current OS user's configuration directory and reuses it on later starts.

The pairing code expires after five minutes and can be used once. A website user can revoke any paired computer. Revoking a device also releases the job it was processing so another paired device can claim it.

## Known fixes baked in

- `transformers` is pinned `>=4.57,<5`: 5.2+ removed `isin_mps_friendly`,
  which `coqui-tts` imports at load time.
- `COQUI_TOS_AGREED=1` is set in code so the CPML acceptance is recorded and the
  model loads without an interactive prompt.

## Troubleshooting

- `cpu - WARNING` cell output: switch the Colab runtime to GPU and re-run.
- Model download stalls: re-run the cell; the download resumes.
- Generate is greyed out: tick the consent statement first.
- Microphone recording only works on localhost or HTTPS.
