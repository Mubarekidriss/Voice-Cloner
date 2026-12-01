# Voice Cloner Worker Agent - Windows x64 CPU installer (Python 3.11)
# Run from the downloaded Worker Agent folder:
# powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_cpu_python311.ps1
# No existing Python installation or Python Launcher is required.
# The AMD Radeon package has a separate install_amd_rocm_python312.ps1 installer.

$ErrorActionPreference = 'Stop'
$ProjectDir = $PSScriptRoot
$RequirementsPath = Join-Path $ProjectDir 'requirements-worker.txt'
$AgentPath = Join-Path $ProjectDir 'local_worker.py'
$VenvDir = Join-Path $ProjectDir '.venv-worker-cpu'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
$ToolsDir = Join-Path $ProjectDir '.worker-tools'
$UvExe = Join-Path $ToolsDir 'uv.exe'

function Initialize-Uv {
    New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

    if (-not (Test-Path -LiteralPath $UvExe)) {
        Write-Host 'Downloading the uv installer (no Python installation is required)...' -ForegroundColor Cyan
        $previousTls = [Net.ServicePointManager]::SecurityProtocol
        $previousInstallDir = $env:UV_INSTALL_DIR
        $previousNoModifyPath = $env:UV_NO_MODIFY_PATH
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $env:UV_INSTALL_DIR = $ToolsDir
            $env:UV_NO_MODIFY_PATH = '1'
            $installerScript = Invoke-RestMethod -Uri 'https://astral.sh/uv/install.ps1'
            Invoke-Expression $installerScript | Out-Host
        }
        finally {
            [Net.ServicePointManager]::SecurityProtocol = $previousTls
            if ($null -eq $previousInstallDir) { Remove-Item Env:UV_INSTALL_DIR -ErrorAction SilentlyContinue }
            else { $env:UV_INSTALL_DIR = $previousInstallDir }
            if ($null -eq $previousNoModifyPath) { Remove-Item Env:UV_NO_MODIFY_PATH -ErrorAction SilentlyContinue }
            else { $env:UV_NO_MODIFY_PATH = $previousNoModifyPath }
        }
    }

    if (-not (Test-Path -LiteralPath $UvExe)) {
        throw "uv installation did not create $UvExe. Check the Internet connection and try again."
    }
    return $UvExe
}

function Invoke-Uv {
    param([Parameter(Mandatory = $true)][string[]]$UvArguments)
    & $script:UvExe @UvArguments
    if ($LASTEXITCODE -ne 0) {
        throw "uv failed (exit code $LASTEXITCODE): $($UvArguments -join ' ')"
    }
}

function Invoke-Pip {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)
    & $script:VenvPython -m pip @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "pip failed (exit code $LASTEXITCODE): $($Arguments -join ' ')"
    }
}

Set-Location $ProjectDir
if (-not (Test-Path -LiteralPath $RequirementsPath)) { throw 'requirements-worker.txt was not found beside this installer.' }
if (-not (Test-Path -LiteralPath $AgentPath)) { throw 'local_worker.py was not found beside this installer.' }
if ($env:PROCESSOR_ARCHITECTURE -notin @('AMD64')) { throw 'This installer requires 64-bit x64 Windows.' }

$script:UvExe = Initialize-Uv
# Keep a Python runtime downloaded by uv inside this Worker Agent folder.
# A compatible system Python is reused; otherwise uv downloads CPython 3.11 here.
$env:UV_PYTHON_INSTALL_DIR = Join-Path $ProjectDir '.python'

$VenvIsValid = $false
if (Test-Path -LiteralPath $VenvPython) {
    & $VenvPython -c "import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine().lower() in ('amd64','x86_64')"
    $VenvIsValid = ($LASTEXITCODE -eq 0)
}
if (-not $VenvIsValid) {
    if (Test-Path -LiteralPath $VenvDir) {
        Write-Host 'Removing an incompatible existing virtual environment...'
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
    }
    Write-Host 'Checking for Python 3.11; downloading a private copy only if no compatible Python is available...' -ForegroundColor Cyan
    Invoke-Uv @('venv', '--python', '3.11', '--seed', $VenvDir)
}

if (-not (Test-Path -LiteralPath $VenvPython)) { throw 'The Python virtual environment was not created.' }
& $VenvPython -c "import platform,sys; assert sys.version_info[:2] == (3,11); assert platform.machine().lower() in ('amd64','x86_64')"
if ($LASTEXITCODE -ne 0) { throw 'The virtual environment must use 64-bit Python 3.11.' }
$script:VenvPython = $VenvPython

Invoke-Pip @('install', '--upgrade', 'pip', 'setuptools', 'wheel')
Write-Host 'Installing CPU-only PyTorch 2.8.0...'
Invoke-Pip @('install', '--index-url', 'https://download.pytorch.org/whl/cpu', 'torch==2.8.0', 'torchaudio==2.8.0')
Write-Host 'Installing XTTS and audio dependencies...'
Invoke-Pip @('install', '-r', $RequirementsPath)

Write-Host 'Verifying PyTorch and Coqui TTS...'
$verify = @'
import platform, torch, torchaudio
from TTS.api import TTS
from modules.tts_engine import load_tts
print("Python:", platform.python_version(), platform.machine())
print("PyTorch:", torch.__version__, "torchaudio:", torchaudio.__version__)
print("CUDA available:", torch.cuda.is_available(), "(CPU installer intentionally uses CPU PyTorch)")
print("Coqui TTS import successful.")
'@
$verifyFile = Join-Path $env:TEMP "voice-cloner-worker-verify-$PID.py"
try {
    Set-Content -LiteralPath $verifyFile -Value $verify -Encoding UTF8
    & $VenvPython $verifyFile
    if ($LASTEXITCODE -ne 0) { throw 'Worker Agent dependency verification failed.' }
}
finally {
    Remove-Item -LiteralPath $verifyFile -Force -ErrorAction SilentlyContinue
}
Invoke-Pip @('check')

Write-Host ''
Write-Host 'Worker Agent CPU installation completed.' -ForegroundColor Green
Write-Host "Environment: $VenvDir"
Write-Host 'Start the Agent (the first run asks for the website URL and a pairing code):'
Write-Host '  .\.venv-worker-cpu\Scripts\python.exe .\local_worker.py'
Write-Host 'The Agent stores the paired device credential in your Windows user AppData folder.'
Write-Host 'The downloaded Python runtime and uv bootstrap are stored locally in .python and .worker-tools.'