# Voice Cloner

**Voice Cloner** is a browser-based text-to-speech and voice-cloning application built with Django and Coqui XTTS v2. It lets an authenticated user provide a short voice reference, enter text, and compare two WAV outputs generated from the same text: a baseline XTTS voice and a voice conditioned on the supplied reference recording.

The hosted application can use a **Worker Agent running on the user's own computer** for model inference. The Agent uses outbound HTTPS polling, so users do not need to expose a local port, configure port forwarding, run Cloudflare Tunnel, or ask the website maintainer to redeploy when their computer reconnects.

> ICS 499 Capstone · Group 12

## Contents

- [What the application does](#what-the-application-does)
- [Generation workflow](#generation-workflow)
- [Worker Agent architecture](#worker-agent-architecture)
- [Supported Worker Agent downloads](#supported-worker-agent-downloads)
- [Install and connect a Worker Agent](#install-and-connect-a-worker-agent)
- [Website deployment](#website-deployment)
- [Responsible use and data handling](#responsible-use-and-data-handling)
- [Project structure](#project-structure)
- [Limitations](#limitations)

## What the application does

- **User accounts:** users can register, sign in, and work within an authenticated website session.
- **Voice recording or upload:** provide a voice sample by uploading an audio file or recording through the browser microphone.
- **Audio validation:** samples must contain usable speech, be 6–30 seconds long, and be no larger than 25 MB.
- **Audio normalization:** prepare the reference as peak-normalized, mono, 22.05 kHz, 16-bit PCM WAV.
- **Text-to-speech:** enter up to 2,000 characters and select a configured language.
- **Side-by-side comparison:** generate a baseline using the configured XTTS speaker (`Ana Florence`) and a second output conditioned on the supplied reference voice.
- **Playback and downloads:** listen to both results in the browser and download the baseline and cloned WAV files.
- **Worker management:** pair multiple computers to an account, see whether each is online, and revoke a device when it should no longer access jobs.
- **Session cleanup:** use **Clear all** to remove the current session's audio and cancel its active generation job.

### Configured languages

The current application configuration includes 17 XTTS language choices:

English, Spanish, French, German, Italian, Portuguese, Polish, Turkish, Russian, Dutch, Czech, Arabic, Chinese (Mandarin), Hungarian, Korean, Japanese, and Hindi.

The application validates the configured language codes against the loaded XTTS model before generation.

## Generation workflow

1. Create an account or sign in.
2. Confirm that the supplied voice belongs to you or that you have the speaker's permission to use it.
3. Upload a voice sample or record one through the browser.
4. Validate and normalize the audio to the reference WAV format.
5. Enter the text and select the language.
6. Start generation. In hosted/remote mode, the website queues the job for a Worker Agent paired to that same account.
7. The Agent generates both outputs locally and returns the WAV files to the website.
8. Listen to, compare, and download the two results.

The same text and language are used for both outputs to make the comparison consistent.

## Worker Agent architecture

In hosted mode, Django handles accounts, browser sessions, audio intake, job creation, and result delivery. XTTS inference runs on a user's paired computer rather than on the web process.

```mermaid
flowchart TD
    Browser[User browser] <-->|HTTPS| Web[Django website]
    Web <--> DB[(PostgreSQL<br/>accounts, workers, jobs)]
    Web -->|Private session audio| Storage[(Private audio storage)]
    Agent[Worker Agent on user's computer] -->|Outbound HTTPS polling| Web
    Agent -->|Claims its owner's jobs| Web
    Agent -->|Loads XTTS v2 and generates locally| Model[Local CPU or supported GPU]
    Agent -->|Uploads baseline and cloned WAV| Web
    Web -->|Displays audio players and downloads| Browser
```

### How pairing works

- A signed-in user generates a pairing code in the website's **Connect your Worker Agent** panel.
- The code is single-use and expires after five minutes.
- The user starts the Agent and provides the website's HTTPS address and the pairing code when prompted.
- The server creates a separate credential for that computer. The database stores a hash of the token; the Agent saves its credential in the current operating-system user's configuration directory.
- The Agent polls for jobs over HTTPS (five seconds by default) and sends periodic heartbeats.
- Jobs are scoped to the account that paired the Agent. A worker cannot claim another user's jobs.
- A user can revoke a paired computer from the website. Job leases and retry handling allow an abandoned job to be reclaimed when a worker disconnects or becomes unavailable.

The Agent makes the connection from the user's computer to the website. It does **not** run a public HTTP server and does not need a tunnel URL. Starting or stopping an Agent does not require a website redeployment.

For detailed package contents, installation commands, and platform-specific run commands, see [`WORKER_AGENT_README.md`](WORKER_AGENT_README.md).

## Supported Worker Agent downloads

The repository currently includes installers for these specific package configurations:

| Download | Python environment | Inference configuration |
| --- | --- | --- |
| Windows x64 CPU | Python 3.11 | CPU PyTorch |
| Windows x64 AMD Radeon | Python 3.12 | Windows ROCm PyTorch; compatible AMD driver required |
| macOS Apple Silicon | Native arm64 Python 3.11 | PyTorch with Apple MPS when available; CPU fallback |
| macOS Intel | Native x86_64 Python 3.11 | CPU PyTorch |
| Linux x86_64 | Python 3.11 | CPU PyTorch on glibc-based distributions |

Each installer bootstraps `uv` inside the extracted Worker Agent folder. It reuses a compatible Python interpreter when available or downloads a managed Python runtime into the package when needed. It then creates the platform-specific virtual environment and installs the matching PyTorch build and Worker Agent dependencies. A system-wide Python installation or a Python package manager is not required.

The Agent downloads XTTS model data on the first generation it processes. An Internet connection is therefore needed for installation, initial dependency/model downloads, and communication with the hosted website.

## Install and connect a Worker Agent

### 1. Extract the matching package

A Worker Agent package contains the common runtime files plus **one** matching installer:

```text
Worker-Agent/
├── local_worker.py
├── config.py
├── requirements-worker.txt
├── modules/
│   ├── __init__.py
│   ├── tts_engine.py
│   └── worker_protocol.py
└── <one platform-specific installer>
```

Extract the package to a folder where the current user has permission to write. The installer creates its local `.worker-tools/`, `.python/` (when required), and virtual-environment folders automatically.

### 2. Run the installer

**Windows x64 CPU — PowerShell:**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_cpu_python311.ps1
```

**Windows x64 AMD Radeon — PowerShell:**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_amd_rocm_python312.ps1
```

**macOS Apple Silicon:**

```bash
bash ./install_macos_apple_silicon.sh
```

**macOS Intel:**

```bash
bash ./install_macos_intel.sh
```

**Linux x86_64 CPU:**

```bash
bash ./install_linux_cpu.sh
```

The installer checks the operating system and processor architecture, bootstraps `uv`, prepares the required Python runtime and virtual environment, installs dependencies, and runs installation checks. The installer prints the command to start the Agent when it finishes.

### 3. Pair the computer

1. Sign in to the Voice Cloner website.
2. Open **Connect your Worker Agent** and choose **Generate pairing code**.
3. Start `local_worker.py` using the command printed by the installer.
4. Enter the website's HTTPS origin and the one-time pairing code when prompted.
5. Leave the Agent running while submitting generation requests through the website.

The first generation on a computer may take longer while XTTS model files are downloaded and loaded. The Agent keeps the model service available for subsequent jobs while it remains running.

### 4. Start the Agent again later

The Agent retains its device credential, so a paired computer does not need a new pairing code each time it starts. Run the same command printed by the installer. To connect the computer to a different website or account, revoke the old device and pair it again.

## Website deployment

The hosted application is designed for a Django deployment such as Render, with PostgreSQL for persistent worker registration and job state.

### Production configuration

Configure these environment variables in the website hosting service:

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Strong, private Django signing key. Required when `DJANGO_DEBUG=false`. |
| `DJANGO_DEBUG` | Set to `false` in production. |
| `VOICE_INFERENCE_MODE` | Set to `remote` so generation is queued for users' Worker Agents. |
| `DATABASE_URL` | Persistent PostgreSQL connection URL. Production settings reject SQLite. |
| `PRIVATE_AUDIO_ROOT` | Optional explicit path for private session audio; configure a persistent disk/mount if files must survive web-service restarts. |

The Render build script is [`build-web.sh`](build-web.sh). It installs web-only dependencies, runs Django checks, collects static files, and applies database migrations. The web dependency set deliberately excludes PyTorch and XTTS because the hosted web process does not perform inference in remote mode.

`PRIVATE_AUDIO_ROOT` must be outside `MEDIA_ROOT`. For example, if a persistent disk is mounted at `/var/data`, a private audio directory could be configured as `/var/data/voice-cloner-private`. Without persistent audio storage, session audio may be lost when the web service restarts even though PostgreSQL worker and job records remain.

### Local Django development

For local development, the settings default to debug mode and local inference unless `VOICE_INFERENCE_MODE=remote` is explicitly selected. Install dependencies from `requirements.txt` using a Python environment and a PyTorch build compatible with the development machine, then run:

```bash
python manage.py migrate
python manage.py runserver
```

Local inference loads XTTS in the Django process. Hosted remote mode instead uses the separately installed Worker Agent described above.

## Responsible use and data handling

- Only use a voice sample that belongs to you or for which you have the speaker's explicit permission.
- Do not use generated speech to impersonate, deceive, harass, or harm another person.
- The website requires the user to acknowledge its voice-use consent statement before audio processing and generation.
- In remote mode, the uploaded sample is normalized by the website; the normalized reference audio and requested text are sent over HTTPS to a Worker Agent paired with the user's account. The two generated WAV files are sent back to the website.
- Audio is stored in a private per-session workspace. **Clear all** cancels active session jobs and removes that session's audio. Inactive workspaces are eligible for cleanup after one hour when the application next processes a request.
- Review the applicable Coqui XTTS model terms and the licenses of third-party dependencies before distributing or operating the application. This repository bundle does not include a project-level license file.

## Project structure

```text
Voice-Cloner/
├── django_site/               # Django project settings and URL configuration
├── modules/
│   ├── models.py               # Worker devices, pairing codes, generation jobs
│   ├── views.py                # Website workflow and generation queue creation
│   ├── worker_views.py         # Pairing, worker API, job lifecycle endpoints
│   ├── worker_protocol.py      # Shared, dependency-light job/audio validation
│   ├── tts_engine.py           # XTTS v2 loading and voice generation
│   ├── audio_validation.py     # Reference recording validation
│   └── audio_utils.py          # Audio normalization utilities
├── templates/                  # Website and authentication pages
├── static/                     # Website styles
├── tests/                      # Worker, inference, TTS, and audio tests
├── local_worker.py             # Locally installed outbound-polling Worker Agent
├── config.py                   # XTTS model, baseline speaker, languages
├── requirements-web.txt        # Hosted web dependencies (no PyTorch/XTTS)
├── requirements-worker.txt     # Local Worker Agent model dependencies
├── requirements.txt            # Combined/local development dependencies
├── build-web.sh                # Hosted website build and migrations
└── WORKER_AGENT_README.md      # Detailed Worker Agent packaging/install guide
```

## Limitations

- Generation speed depends on the user's hardware. CPU inference can be considerably slower than a supported GPU configuration.
- The included downloadable packages cover only the operating-system/architecture combinations in the support table. Other GPU and operating-system combinations need their own compatible PyTorch build and tested installer before being advertised as supported.
- The Windows AMD package requires a compatible AMD Radeon GPU and Windows driver. The installer installs Python and ROCm/PyTorch user-space packages; it does not install or update the graphics driver.
- Apple Silicon MPS acceleration is used only when available in the installed PyTorch/macOS configuration; otherwise the engine can fall back to CPU.
- The Linux CPU package targets x86_64 glibc distributions and does not support Alpine/musl.
- A Worker Agent must be running and paired to the account for that computer to process jobs. If no paired Agent is available, a hosted generation remains queued until a worker can claim it.

---

**Project:** ICS 499 Capstone · Group 12  
**Application:** Voice Cloner  
**Inference model:** Coqui XTTS v2