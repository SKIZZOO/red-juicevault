# Run after shutting down Red. The default repairs playback only.
[CmdletBinding()]
param(
    [string]$Venv = "$env:USERPROFILE\redenv",
    [switch]$UpdateRed,
    [switch]$Garmin
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Venv).Path
$python = Join-Path $root 'Scripts\python.exe'
$updater = Join-Path $root 'Scripts\redbot-update.exe'
if (!(Test-Path -LiteralPath (Join-Path $root 'pyvenv.cfg')) -or !(Test-Path -LiteralPath $python)) {
    throw 'Select the Red virtual environment with -Venv.'
}
function Invoke-RedPython {
    & $python -X utf8 @args
    if ($LASTEXITCODE -ne 0) { throw 'Red environment check or installation failed. See output above.' }
}

$oldPath = $env:Path
$oldVenv = $env:VIRTUAL_ENV
$oldEncoding = $env:PYTHONUTF8
try {
    $env:VIRTUAL_ENV = $root
    $env:Path = "$(Join-Path $root 'Scripts');$oldPath"
    $env:PYTHONUTF8 = '1'
    Invoke-RedPython -c "import redbot,sys; print(sys.executable, 'Red', redbot.__version__)"
    if ($UpdateRed) {
        if (!(Test-Path -LiteralPath $updater)) {
            throw 'For Red before 3.5.25 follow https://docs.discord.red/en/stable/update_red.html first.'
        }
        & $updater
        if ($LASTEXITCODE -ne 0) { throw 'Red update failed. Resolve the updater error first.' }
    }
    $version = Invoke-RedPython -c "import importlib.metadata as m; print(m.version('discord.py'))"
    $packages = @("discord.py[voice]==$version", "imageio-ffmpeg>=0.5")
    if ($version -in @('2.7.0', '2.7.1')) { $packages += 'davey==0.1.7' }
    if ($Garmin) { $packages += @('discord-ext-voice-recv', 'SpeechRecognition') }
    Invoke-RedPython -m pip install --no-input --only-binary=:all: @packages
    Invoke-RedPython -m pip check
    Invoke-RedPython -c "import imageio_ffmpeg,subprocess; subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-version'], stdout=subprocess.DEVNULL, check=True)"
    Invoke-RedPython -c "import redbot,discord,nacl.secret,davey; print('Red',redbot.__version__,'discord.py',discord.__version__,'davey',davey.__version__); assert discord.__version__ not in ('2.7.0','2.7.1') or davey.__version__ == '0.1.7', 'Incompatible davey'; assert discord.voice_client.has_nacl and discord.voice_client.has_dave, 'Voice is unavailable'"
    if ($Garmin) { Invoke-RedPython -c "from discord.ext import voice_recv; import speech_recognition" }
    Write-Host 'Voice dependencies verified. Start Red normally, run [p]cog update, then [p]jv status.'
} finally {
    $env:Path = $oldPath
    $env:VIRTUAL_ENV = $oldVenv
    $env:PYTHONUTF8 = $oldEncoding
}
