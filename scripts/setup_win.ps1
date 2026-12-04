# Merope setup on Windows 10/11. Merope.exe runs this hidden behind its setup window on a first start; it also
# works by hand:  powershell -ExecutionPolicy Bypass -File scripts\setup_win.ps1
# No admin, no installers, no console windows of its own:
#   python    uv (one exe in bin\) makes .venv with its own Python 3.12 in python\  (an existing .venv is kept)
#   packages  requirements.txt + kokoro-onnx
#   voice     the Kokoro voice model in models\
#   ears      the speech-recognition model (config stt.model), so her first "hello" isn't a long wait
#   claude    Claude Code (the CLI Merope answers through), if it isn't installed yet
# Progress goes to stdout as lines the setup window reads: @@STEP id, @@DONE id, @@PCT n, @@INFO text,
# @@WARN text, @@FAIL text, @@OK. Safe to run again: pieces already there are kept.
param([switch]$Start)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Say([string]$s) { [Console]::Out.WriteLine($s); [Console]::Out.Flush() }
$script:step = "setup"
trap { Say "@@FAIL ${script:step}: $($_.Exception.Message)"; exit 1 }
function Begin([string]$id) { $script:step = $id; Say "@@STEP $id" }
function Done([string]$id) { Say "@@DONE $id" }

Set-Location (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path
foreach ($d in "data", "models", "bin") { New-Item -ItemType Directory -Force $d | Out-Null }
$env:UV_PYTHON_INSTALL_DIR = Join-Path $root "python"

function Run([string]$exe, [string[]]$argv) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"     # a native tool's stderr is progress text, not an error
    & $exe @argv 2>&1 | ForEach-Object { Say ("@@INFO " + "$_") }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0) { throw "$(Split-Path $exe -Leaf) stopped with code $code" }
}

function Fetch([string]$url, [string]$out, [long]$size) {
    if ((Test-Path $out) -and ($size -le 0 -or (Get-Item $out).Length -eq $size)) { return }
    $req = [Net.HttpWebRequest]::Create($url)
    $req.UserAgent = "merope-setup"
    $resp = $req.GetResponse()
    $total = if ($size -gt 0) { $size } else { $resp.ContentLength }
    $in = $resp.GetResponseStream()
    $fs = [IO.File]::Create("$out.part")
    $buf = New-Object byte[] 1048576
    $got = 0; $last = -1
    try {
        while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
            $fs.Write($buf, 0, $n); $got += $n
            if ($total -gt 0) {
                $pct = [int](100 * $got / $total)
                if ($pct -ne $last) { Say "@@PCT $pct"; $last = $pct }
            }
        }
    } finally { $fs.Close(); $in.Close(); $resp.Close() }
    Move-Item -Force "$out.part" $out
}

# ------------------------------------------------------------------------------------------------ python
Begin "python"
$vpy = Join-Path $root ".venv\Scripts\python.exe"
$uv = Join-Path $root "bin\uv.exe"
if (-not (Test-Path $uv)) {
    Say "@@INFO Downloading uv (Python installer)..."
    $tmp = Join-Path $env:TEMP ("merope-uv-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force $tmp | Out-Null
    Fetch "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" "$tmp\uv.zip" 0
    Expand-Archive "$tmp\uv.zip" -DestinationPath "$tmp\x" -Force
    $found = Get-ChildItem "$tmp\x" -Recurse -Filter uv.exe | Select-Object -First 1
    if (-not $found) { throw "the uv download had no uv.exe" }
    Copy-Item $found.FullName $uv -Force
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
if (-not (Test-Path $vpy)) {
    Say "@@INFO Getting Python 3.12..."
    Run $uv @("venv", "--seed", "--python-preference", "only-managed", "--python", "3.12", ".venv")
}
Done "python"

# ------------------------------------------------------------------------------------------------ packages
Begin "packages"
Say "@@INFO Installing Python packages (the first time takes a few minutes)..."
Run $uv @("pip", "install", "--python", $vpy, "-r", "requirements.txt", "kokoro-onnx")
Done "packages"

# ------------------------------------------------------------------------------------------------ voice
Begin "voice"
$kokoro = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
Say "@@INFO Downloading her voice (350 MB)..."
Fetch "$kokoro/kokoro-v1.0.onnx" "models\kokoro-v1.0.onnx" 325532387
Fetch "$kokoro/voices-v1.0.bin" "models\voices-v1.0.bin" 28214398
Done "voice"

# ------------------------------------------------------------------------------------------------ ears
Begin "ears"
Say "@@INFO Downloading speech recognition (about 1.6 GB)..."
try {
    Run $vpy @("-c", "import json,pathlib as p;c=p.Path('config.json');c=c if c.exists() else p.Path('config.default.json');m=json.loads(c.read_text(encoding='utf-8')).get('stt',{}).get('model','large-v3-turbo');from faster_whisper import download_model;download_model(m);print('ready:',m)")
} catch { Say "@@WARN speech model: $($_.Exception.Message) (Merope downloads it on her first start instead)" }
Done "ears"

# ------------------------------------------------------------------------------------------------ claude
Begin "claude"
$claude = Join-Path $env:USERPROFILE ".local\bin\claude.exe"
if ((Get-Command claude -ErrorAction SilentlyContinue) -or (Test-Path $claude)) {
    Say "@@INFO Claude Code is already installed"
} else {
    Say "@@INFO Installing Claude Code..."
    try {
        $s = Invoke-RestMethod -UseBasicParsing "https://claude.ai/install.ps1"
        & ([scriptblock]::Create($s)) *>&1 | ForEach-Object { Say ("@@INFO " + "$_") }
    } catch { Say "@@WARN Claude Code: $($_.Exception.Message) (install it from claude.com/claude-code later)" }
}
Done "claude"

Say "@@OK"
if ($Start -and (Test-Path "Merope.exe")) { Start-Process (Join-Path $root "Merope.exe") }
