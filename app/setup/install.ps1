# Toolkit installer - started by "Install Toolkit.bat" in the Toolkit folder.
# Builds Toolkit from the code in this app folder and installs it for the current user (no admin needed)
# into %LOCALAPPDATA%\Programs\Toolkit, with Desktop + Start Menu shortcuts and an entry in Settings > Apps.
# Use it to try out changes on your own PC. Everyone else installs from the GitHub releases, and their
# copies update themselves from there.
# Settings, history, backgrounds and helper tools are kept in %LOCALAPPDATA%\Toolkit and are never touched.

$ErrorActionPreference = 'Stop'

# Works whether run as a file or (to get round school script policies) as a script block.
$SetupDir  = if ($PSScriptRoot) { $PSScriptRoot } else { $env:TK_SETUP }
$AppSrc    = Split-Path -Parent $SetupDir                      # ...\Toolkit\app
$TopDir    = Split-Path -Parent $AppSrc                        # ...\Toolkit
$Work      = Join-Path $env:LOCALAPPDATA 'Toolkit\build'      # build files live outside OneDrive
$Venv      = Join-Path $Work 'venv'
$VenvPy    = Join-Path $Venv 'Scripts\python.exe'
$Releases  = Join-Path $Work 'releases'
$AppDir    = Join-Path $env:LOCALAPPDATA 'Programs\Toolkit'
$LogFile   = Join-Path $SetupDir 'install-log.txt'
$ModelSha  = '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a'
$ModelUrl  = 'https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx'
$NoBom     = New-Object System.Text.UTF8Encoding($false)

try { Start-Transcript -Path $LogFile -Force | Out-Null } catch {}
$Host.UI.RawUI.WindowTitle = 'Installing Toolkit'

function Say($text, $color = 'White') { Write-Host ''; Write-Host "  $text" -ForegroundColor $color }
function Note($text) { Write-Host "    $text" -ForegroundColor DarkGray }
function Step($n, $text) { Write-Host ''; Write-Host "  [$n/6] $text" -ForegroundColor Cyan }
function Ask($question) { $a = Read-Host "  $question [Y/n]"; return ($a -notmatch '^\s*n') }

# Run a program in this window and wait for it. (Start-Process keeps its normal messages
# from being treated as errors by PowerShell.)
function Run($exe, [string[]]$argv, $what, $dir = $AppSrc) {
    $cmd = Get-Command $exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { $exe = $cmd.Source }
    $quoted = foreach ($a in $argv) { if ($a -match '[\s"]') { '"' + ($a -replace '"', '\"') + '"' } else { $a } }
    $p = Start-Process -FilePath $exe -ArgumentList ($quoted -join ' ') -WorkingDirectory $dir -NoNewWindow -Wait -PassThru
    $null = $p.Handle
    if ($p.ExitCode -ne 0) { throw "$what didn't work (code $($p.ExitCode)). See the messages above." }
}

# Run a program and return what it prints (blank if it fails).
function Capture($exe, [string[]]$argv) {
    $ErrorActionPreference = 'Continue'
    try { $out = & $exe @argv 2>$null; if ($LASTEXITCODE -eq 0) { return (($out | Out-String).Trim()) } } catch {}
    return ''
}

function Download($url, $dest) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    # BITS first (shows progress, copes with school proxies), then a plain download.
    try {
        Import-Module BitsTransfer -ErrorAction Stop
        Start-BitsTransfer -Source $url -Destination $dest -DisplayName 'Toolkit' -Description 'Downloading' -ErrorAction Stop
        if ((Test-Path $dest) -and (Get-Item $dest).Length -gt 0) { return }
    } catch { Note "(BITS unavailable, using a direct download: $($_.Exception.Message))" }
    $wc = New-Object System.Net.WebClient
    $wc.Headers.Add('User-Agent', 'Toolkit-Installer')
    if ($wc.Proxy) { $wc.Proxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials }
    $wc.DownloadFile($url, $dest)
}

function Find-Python {
    $cands = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $cands += , @('py', '-3') }
    if (Get-Command python -ErrorAction SilentlyContinue) { $cands += , @('python') }
    foreach ($c in $cands) {
        $pre = @($c | Select-Object -Skip 1)
        $v = Capture $c[0] ($pre + @('-c', "import sys; print(sys.version.split()[0] if sys.version_info >= (3, 10) else '')"))
        if ($v) { return @{ Exe = $c[0]; Pre = $pre; Version = $v } }
    }
    return $null
}

function Find-Iscc {
    foreach ($p in @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe")) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Stop-Toolkit {
    Get-Process -Name 'Toolkit', 'AVToolkit', 'MediaDownloader' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

Write-Host ''
Write-Host '  ==============================================' -ForegroundColor DarkCyan
Write-Host '    Toolkit  -  build & install' -ForegroundColor White
Write-Host '  ==============================================' -ForegroundColor DarkCyan

try {
    New-Item -ItemType Directory -Force -Path $Work | Out-Null

    # 1. Close Toolkit if it's running; tidy build files from the old "MediaDownloader" name
    Step 1 'Getting ready'
    Stop-Toolkit
    $oldWork = Join-Path $env:LOCALAPPDATA 'MediaDownloader\build'
    if (Test-Path $oldWork) { Remove-Item -Recurse -Force $oldWork -ErrorAction SilentlyContinue }

    # 2. Python (only needed to build - the finished app doesn't need it)
    Step 2 'Checking for Python 3.10 or newer'
    $python = Find-Python
    if (-not $python) {
        Say 'Python 3.10 or newer is needed to build Toolkit. This is a one-time thing.' 'Yellow'
        if ((Get-Command winget -ErrorAction SilentlyContinue) -and (Ask 'Install Python 3.12 now with winget?')) {
            Run 'winget' @('install', '-e', '--id', 'Python.Python.3.12', '--scope', 'user', '--accept-package-agreements', '--accept-source-agreements') 'Installing Python'
            Say 'Python is installed. Close this window and double-click "Install Toolkit" again.' 'Green'
            Write-Host ''; Read-Host '  Press Enter to close' | Out-Null
            try { Stop-Transcript | Out-Null } catch {}
            exit 2
        }
        throw 'Install Python from https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH"), then run "Install Toolkit" again.'
    }
    Note "Using Python $($python.Version)"

    # 3. Build environment + packages
    Step 3 'Getting the build tools (the first time takes a few minutes)'
    if (-not (Test-Path $VenvPy)) {
        Run $python.Exe ($python.Pre + @('-m', 'venv', $Venv)) 'Creating the build environment'
    }
    Run $VenvPy @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--upgrade', 'pip') 'Updating pip'
    Run $VenvPy @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--upgrade', '-r', 'requirements.txt', 'pyinstaller') 'Installing packages'

    Push-Location $AppSrc
    try { $Version = Capture $VenvPy @('-c', 'import toolkit; print(toolkit.__version__)') } finally { Pop-Location }
    if (-not $Version) { throw "Couldn't read the Toolkit version from app\version.json." }

    # 4. Background Remover AI model (fetched once, here, then built into the app - it runs offline)
    Step 4 'Checking the Background Remover AI model'
    $modelDir = Join-Path $Work 'models'
    New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
    $model = Join-Path $modelDir 'isnet-general-use.onnx'
    Remove-Item (Join-Path $modelDir 'u2net_human_seg.onnx') -Force -ErrorAction SilentlyContinue   # older, less accurate model
    $localModel = Join-Path $AppSrc 'models\isnet-general-use.onnx'
    if (-not (Test-Path $model) -and (Test-Path $localModel)) { Copy-Item $localModel $model -Force }
    if (-not (Test-Path $model)) {
        Note 'Downloading it - one time only, about 170 MB ...'
        try { Download $ModelUrl "$model.part"; Move-Item -Force "$model.part" $model }
        catch { Remove-Item "$model.part" -Force -ErrorAction SilentlyContinue }
    }
    $env:TOOLKIT_MODEL = ''
    if ((Test-Path $model) -and ((Get-FileHash -Algorithm SHA256 $model).Hash -eq $ModelSha)) {
        $env:TOOLKIT_MODEL = $model
        Note 'AI model checked - it will be built into Toolkit and run offline.'
    } else {
        Remove-Item $model -Force -ErrorAction SilentlyContinue
        Write-Host "    Couldn't get the AI model, so the Background Remover will use Windows Paint." -ForegroundColor Yellow
        Write-Host '    To add it: download isnet-general-use.onnx on another network, put it in a "models"' -ForegroundColor Yellow
        Write-Host '    folder inside Toolkit\app, and run "Install Toolkit" again.' -ForegroundColor Yellow
    }

    # 5. Build Toolkit.exe
    Step 5 "Building Toolkit $Version"
    Run $VenvPy @('-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN',
                  '--distpath', (Join-Path $Work 'dist'), '--workpath', (Join-Path $Work 'tmp'), 'Toolkit.spec') 'Building Toolkit'
    $dist = Join-Path $Work 'dist\Toolkit'

    # 6. Install on this PC - with a proper installer (Inno Setup), if possible
    Step 6 'Installing'
    $iscc = Find-Iscc
    if (-not $iscc -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Say 'To make a proper installer (the same kind the GitHub releases use), the free Inno Setup tool is needed.' 'Gray'
        if (Ask 'Install Inno Setup now with winget?') {
            try { Run 'winget' @('install', '-e', '--id', 'JRSoftware.InnoSetup', '--scope', 'user', '--accept-package-agreements', '--accept-source-agreements') 'Installing Inno Setup' } catch { Note $_.Exception.Message }
            $iscc = Find-Iscc
        }
    }
    $setup = $null
    if ($iscc) {
        Note 'Making the installer ...'
        Run $iscc @('/Q', "/DAppVersion=$Version", "/DDistDir=$dist", "/DOutDir=$Releases",
                    ('/DIconFile=' + (Join-Path $AppSrc 'assets\icon.ico')), (Join-Path $SetupDir 'installer.iss')) 'Making the installer'
        $setup = Join-Path $Releases "Toolkit-Setup-$Version.exe"
        Stop-Toolkit
        Run $setup @('/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', '/TASKS=desktopicon') 'Installing Toolkit'
        Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Toolkit' -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        # No Inno Setup: copy the files straight in.
        Stop-Toolkit
        Start-Sleep -Milliseconds 600
        if (Test-Path $AppDir) {
            for ($i = 0; $i -lt 10; $i++) {
                try { Remove-Item -Recurse -Force $AppDir -ErrorAction Stop; break }
                catch { Stop-Toolkit; Start-Sleep -Seconds 1 }
            }
            if (Test-Path $AppDir) { throw 'The old version is still open. Close Toolkit and run the installer again.' }
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $AppDir) | Out-Null
        Copy-Item -Recurse -Force $dist $AppDir
        Copy-Item (Join-Path $SetupDir 'uninstall.ps1') $AppDir -Force
        $exePath = Join-Path $AppDir 'Toolkit.exe'
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
            $s = $shell.CreateShortcut((Join-Path $folder 'Toolkit.lnk'))
            $s.TargetPath = $exePath; $s.WorkingDirectory = $AppDir; $s.IconLocation = "$exePath,0"; $s.Description = 'Toolkit'
            $s.Save()
        }
        $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Toolkit'
        New-Item -Path $key -Force | Out-Null
        $size = [int]((Get-ChildItem $AppDir -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
        $props = @{
            DisplayName = 'Toolkit'; DisplayVersion = $Version; Publisher = 'Toolkit'
            DisplayIcon = $exePath; InstallLocation = $AppDir; EstimatedSize = $size; NoModify = 1; NoRepair = 1
            UninstallString = "powershell.exe -NoProfile -WindowStyle Hidden -Command `"& ([scriptblock]::Create([IO.File]::ReadAllText('$AppDir\uninstall.ps1')))`""
        }
        foreach ($k in $props.Keys) {
            $type = if ($props[$k] -is [int]) { 'DWord' } else { 'String' }
            New-ItemProperty -Path $key -Name $k -Value $props[$k] -PropertyType $type -Force | Out-Null
        }
    }
    # Earlier names of the app (settings and history are kept)
    foreach ($old in @('AV Toolkit', 'Media Downloader')) {
        Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA "Programs\$old") -ErrorAction SilentlyContinue
        foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
            Remove-Item (Join-Path $folder "$old.lnk") -Force -ErrorAction SilentlyContinue
        }
    }

    Say "Toolkit $Version is installed." 'Green'
    Say 'Open it from the desktop shortcut or the Start menu. Starting it now...' 'Gray'
    # Start it through Explorer so it's separate from this window (closing the window must not close the app).
    Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + (Join-Path $AppDir 'Toolkit.exe') + '"')
    Start-Sleep -Seconds 3
    $ok = $true
}
catch {
    Say 'Installation did not finish.' 'Red'
    Say $_.Exception.Message 'Yellow'
    Say "A log was saved to: $LogFile" 'Gray'
    $ok = $false
}
finally {
    try { Stop-Transcript | Out-Null } catch {}
}
if (-not $ok) { Write-Host ''; Read-Host '  Press Enter to close' | Out-Null; exit 2 }   # 2 = ran, showed its own error
exit 0
