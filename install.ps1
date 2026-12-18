param(
    [switch]$Uninstall,
    [switch]$Purge,
    [switch]$NoStart,
    [string]$Branch
)

# lovelylyrics installer for Windows 10/11 (Windows PowerShell 5.1 and 7).
# Installs for the current user only - no admin password is needed.
#
#   irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.ps1 | iex
#   .\install.ps1              install / upgrade and start it
#   .\install.ps1 -Uninstall   remove it (same as: lyly uninstall)
#   .\install.ps1 -Branch darker-tunnel
#                             install a branch of the repository instead of a release
#                             (new looks before they are released; same as: lyly update --branch NAME)
#
# A branch from the web, with that branch's own installer:
#   $env:LYL_BRANCH = "darker-tunnel"; irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/darker-tunnel/install.ps1 | iex
#
# Environment knobs:
#   LYL_DOWNLOAD=<url>   download the release archive from this exact URL
#   LYL_SOURCE=<dir>     install from a local checkout/archive folder instead
#   LYL_VERSION=<tag>    download that GitHub release instead of the newest
#   LYL_BRANCH=<name>    download that branch instead of a release (as -Branch)
#   LYL_NO_SERVICE=1     install files and the lyly command, skip the service
#   LYL_REINSTALL=0      already installed: just open it, don't reinstall
#   LYL_REINSTALL=1      already installed: reinstall without asking

$script:LylRepoUrl = "https://github.com/Wizhill05/lovelylyrics"
$script:LylScriptRoot = $PSScriptRoot

function Lyl-WriteDetail {
    param([string]$Message)
    if ($env:LYL_DEBUG -eq '1') {
        Write-Host ("Details: " + $Message)
    }
}

function Lyl-DownloadFile {
    param(
        [string]$Url,
        [string]$OutFile,
        [string]$FailMessage
    )
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $OutFile
        return $true
    }
    catch {
        Write-Host $FailMessage
        Lyl-WriteDetail $_.Exception.Message
        return $false
    }
}

function Lyl-ResolveSourceRoot {
    param([string]$Dir)
    if ([string]::IsNullOrEmpty($Dir)) {
        return $null
    }
    $helperDir = Join-Path $Dir "helper"
    if (Test-Path -LiteralPath $helperDir -PathType Container) {
        return $Dir
    }
    $inner = Join-Path $Dir "lovelylyrics"
    $innerHelper = Join-Path $inner "helper"
    if (Test-Path -LiteralPath $innerHelper -PathType Container) {
        return $inner
    }
    # A branch archive from GitHub: one folder named after the repository and the branch.
    $subDirs = @(Get-ChildItem -LiteralPath $Dir -Directory -ErrorAction SilentlyContinue)
    if ($subDirs.Count -eq 1) {
        $only = $subDirs[0].FullName
        if (Test-Path -LiteralPath (Join-Path $only "helper") -PathType Container) {
            return $only
        }
    }
    return $null
}

function Lyl-RemoveIfExists {
    param(
        [string]$Path,
        [switch]$Recurse
    )
    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Force -Recurse:$Recurse -ErrorAction Stop
    }
}

function Lyl-GetPort {
    param([string]$ConfigDir)
    $port = 47523
    try {
        $configPath = Join-Path $ConfigDir "config.json"
        if (Test-Path -LiteralPath $configPath -PathType Leaf) {
            $json = Get-Content -LiteralPath $configPath -Raw
            $cfg = $json | ConvertFrom-Json
            if ($null -ne $cfg.port) {
                $candidate = [int]$cfg.port
                if ($candidate -ge 1 -and $candidate -le 65535) {
                    $port = $candidate
                }
            }
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
    return $port
}

function Lyl-TestHelper {
    param([int]$Port)
    $url = "http://127.0.0.1:{0}/" -f $Port
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
        return ($resp.StatusCode -eq 200)
    }
    catch {
        try {
            if ($null -ne $_.Exception.Response) {
                return ([int]$_.Exception.Response.StatusCode -eq 200)
            }
        }
        catch {
        }
        return $false
    }
}

function Lyl-WaitForHelper {
    param([int]$Port)
    for ($i = 1; $i -le 15; $i++) {
        if (Lyl-TestHelper -Port $Port) {
            return $true
        }
        if ($i -lt 15) {
            Start-Sleep -Seconds 1
        }
    }
    return $false
}

function Lyl-TestInteractiveSession {
    try {
        if (-not [Environment]::UserInteractive) {
            return $false
        }
    }
    catch {
        return $false
    }
    try {
        if ([Console]::IsInputRedirected) {
            return $false
        }
    }
    catch {
        return $false
    }
    return $true
}

function Lyl-InvokeInstalledLyly {
    param(
        [hashtable]$Paths,
        [string[]]$Arguments
    )
    $result = @{ ExitCode = 127; Output = "" }
    $lylCmd = Join-Path $Paths["BinDir"] "lyly.cmd"
    if (Test-Path -LiteralPath $lylCmd -PathType Leaf) {
        try {
            $lines = & $lylCmd @Arguments 2>&1
            $result["Output"] = ($lines | Out-String)
            if ($null -ne $LASTEXITCODE) {
                $result["ExitCode"] = $LASTEXITCODE
            }
            else {
                $result["ExitCode"] = 0
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            $result["Output"] = $_.Exception.Message
        }
        return $result
    }
    $pythonExeLocal = $Paths["PythonExe"]
    if (Test-Path -LiteralPath $pythonExeLocal -PathType Leaf) {
        $oldPythonPath = $env:PYTHONPATH
        try {
            $env:PYTHONPATH = $Paths["AppHelperDir"]
            $lines = & $pythonExeLocal -m lovelylyrics.cli @Arguments 2>&1
            $result["Output"] = ($lines | Out-String)
            if ($null -ne $LASTEXITCODE) {
                $result["ExitCode"] = $LASTEXITCODE
            }
            else {
                $result["ExitCode"] = 0
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            $result["Output"] = $_.Exception.Message
        }
        finally {
            $env:PYTHONPATH = $oldPythonPath
        }
        return $result
    }
    return $result
}

function Lyl-OpenExistingInstall {
    param(
        [hashtable]$Paths,
        [string]$VersionText
    )
    if ([string]::IsNullOrEmpty($VersionText)) {
        Write-Host "Opening lovelylyrics..."
    }
    else {
        Write-Host "Opening lovelylyrics $VersionText..."
    }
    $status = Lyl-InvokeInstalledLyly -Paths $Paths -Arguments @("status")
    $needsStart = $false
    if ($status["ExitCode"] -ne 0) {
        $needsStart = $true
    }
    if ([string]$status["Output"] -like "*not running*") {
        $needsStart = $true
    }
    if ($needsStart) {
        $started = Lyl-InvokeInstalledLyly -Paths $Paths -Arguments @("start")
        $startOut = ([string]$started["Output"]).Trim()
        if (-not [string]::IsNullOrEmpty($startOut)) {
            Write-Host $startOut
        }
    }
    $opened = Lyl-InvokeInstalledLyly -Paths $Paths -Arguments @("open")
    $openedOut = ([string]$opened["Output"]).Trim()
    if (-not [string]::IsNullOrEmpty($openedOut)) {
        Write-Host $openedOut
    }
    return $true
}

function Lyl-StopExistingHelper {
    param([hashtable]$Paths)
    try {
        $task = Get-ScheduledTask -TaskName "lovelylyrics" -ErrorAction SilentlyContinue
        if ($null -ne $task) {
            Stop-ScheduledTask -TaskName "lovelylyrics" -ErrorAction SilentlyContinue
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
    try {
        $appDir = $Paths["AppDir"]
        $running = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ExecutablePath -and $_.CommandLine -like "*lovelylyrics*" -and
            $_.ExecutablePath.StartsWith($appDir, [System.StringComparison]::OrdinalIgnoreCase)
        })
        foreach ($proc in $running) {
            try {
                Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
            }
            catch {
            }
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
    Start-Sleep -Milliseconds 500
}

function Lyl-ConvertToPythonLiteral {
    param([string]$Value)
    $escaped = $Value.Replace('\', '\\').Replace('"', '\"')
    return ('"{0}"' -f $escaped)
}

function Lyl-WriteRunWrapper {
    param([hashtable]$Paths)
    $logLiteral = Lyl-ConvertToPythonLiteral $Paths["LogFile"]
    $appLiteral = Lyl-ConvertToPythonLiteral $Paths["AppDir"]
    $helperLiteral = Lyl-ConvertToPythonLiteral $Paths["AppHelperDir"]
    $lines = @(
        'import os',
        'import runpy',
        'import sys',
        '',
        ('LOG_FILE = ' + $logLiteral),
        ('APP_DIR = ' + $appLiteral),
        ('HELPER_DIR = ' + $helperLiteral),
        '',
        'try:',
        '    if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 5 * 1024 * 1024:',
        '        with open(LOG_FILE, "w", encoding="utf-8"):',
        '            pass',
        'except Exception:',
        '    pass',
        '',
        '_log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)',
        'sys.stdout = _log',
        'sys.stderr = _log',
        'try:',
        '    sys.stdin = open(os.devnull, "r")',
        'except Exception:',
        '    pass',
        '',
        '_existing = os.environ.get("PYTHONPATH")',
        'os.environ["PYTHONPATH"] = HELPER_DIR + (os.pathsep + _existing if _existing else "")',
        'sys.path.insert(0, HELPER_DIR)',
        'sys.argv = ["lovelylyrics"]',
        'runpy.run_module("lovelylyrics", run_name="__main__")',
        ''
    )
    $text = ($lines -join "`r`n")
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Paths["WrapperPath"], $text, $encoding)
}

function Lyl-AddBinToUserPath {
    param([string]$BinDir)
    try {
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        $found = $false
        if (-not [string]::IsNullOrEmpty($userPath)) {
            foreach ($part in $userPath.Split(';')) {
                if ($part.Trim().TrimEnd('\').Equals($BinDir.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)) {
                    $found = $true
                }
            }
        }
        if (-not $found) {
            if ([string]::IsNullOrEmpty($userPath)) {
                $newPath = $BinDir
            }
            elseif ($userPath.EndsWith(';')) {
                $newPath = $userPath + $BinDir
            }
            else {
                $newPath = $userPath + ';' + $BinDir
            }
            [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        }
    }
    catch {
        Write-Host "I could not add the lyly command to your PATH. You can still run it from $BinDir\lyly.cmd"
        Lyl-WriteDetail $_.Exception.Message
    }
    try {
        $inSession = $false
        foreach ($part in $env:Path.Split(';')) {
            if ($part.Trim().TrimEnd('\').Equals($BinDir.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)) {
                $inSession = $true
            }
        }
        if (-not $inSession) {
            $env:Path = $env:Path + ';' + $BinDir
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
}

function Lyl-RemoveBinFromUserPath {
    param([string]$BinDir)
    try {
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        if (-not [string]::IsNullOrEmpty($userPath)) {
            $kept = @()
            foreach ($part in $userPath.Split(';')) {
                if (-not $part.Trim().TrimEnd('\').Equals($BinDir.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)) {
                    $kept += $part
                }
            }
            [Environment]::SetEnvironmentVariable("Path", ($kept -join ';'), "User")
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
}

function Lyl-RemoveWindowsService {
    param([hashtable]$Paths)
    try {
        $task = Get-ScheduledTask -TaskName "lovelylyrics" -ErrorAction SilentlyContinue
        if ($null -ne $task) {
            Stop-ScheduledTask -TaskName "lovelylyrics" -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName "lovelylyrics" -Confirm:$false -ErrorAction SilentlyContinue
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
    try {
        $startupDir = [Environment]::GetFolderPath("Startup")
        $shortcutPath = Join-Path $startupDir "lovelylyrics.lnk"
        if (Test-Path -LiteralPath $shortcutPath) {
            Remove-Item -LiteralPath $shortcutPath -Force -ErrorAction SilentlyContinue
        }
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
    }
}

function Lyl-InstallWindowsService {
    param(
        [hashtable]$Paths,
        [string]$PythonW,
        [string]$WrapperPath
    )
    $registered = $false
    try {
        $action = New-ScheduledTaskAction -Execute $PythonW -Argument ('"{0}"' -f $WrapperPath) -WorkingDirectory $Paths["AppDir"]
        $currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        # Bound to this user: a trigger for "any user" needs admin rights.
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
        $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
        try {
            $settings.Hidden = $true
        }
        catch {
        }
        Register-ScheduledTask -TaskName "lovelylyrics" -Description "lovelylyrics helper (background lyrics service)" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
        $registered = $true
    }
    catch {
        $registered = $false
        Lyl-WriteDetail $_.Exception.Message
        Write-Host "I could not create the background task, so I will use a sign-in shortcut instead."
    }
    if ($registered) {
        try {
            Stop-ScheduledTask -TaskName "lovelylyrics" -ErrorAction SilentlyContinue
            Start-ScheduledTask -TaskName "lovelylyrics"
            return $true
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "The background task is set up, but I could not start it just now. Type 'lyly start' after opening a new PowerShell window."
            return $false
        }
    }
    try {
        $startupDir = [Environment]::GetFolderPath("Startup")
        $shortcutPath = Join-Path $startupDir "lovelylyrics.lnk"
        $wshell = New-Object -ComObject WScript.Shell
        $shortcut = $wshell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = $PythonW
        $shortcut.Arguments = '"' + $WrapperPath + '"'
        $shortcut.WorkingDirectory = $Paths["AppDir"]
        $shortcut.WindowStyle = 7
        $shortcut.Description = "lovelylyrics helper"
        $shortcut.Save()
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
        Write-Host "I could not set lovelylyrics to start in the background. Type 'lyly start' after opening a new PowerShell window."
        return $false
    }
    try {
        Start-Process -FilePath $PythonW -ArgumentList ('"{0}"' -f $WrapperPath) -WorkingDirectory $Paths["AppDir"] -WindowStyle Hidden
        return $true
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
        Write-Host "I could not start lovelylyrics in the background just now. Type 'lyly start' after opening a new PowerShell window."
        return $false
    }
}

function Invoke-LylInstallerMain {
    param(
        [switch]$Uninstall,
        [switch]$Purge,
        [switch]$NoStart,
        [string]$Branch
    )
    $ErrorActionPreference = 'Stop'
    if ([string]::IsNullOrEmpty($Branch)) {
        $Branch = $env:LYL_BRANCH
    }
    # Branch names as GitHub allows them, nothing that could leave the archive URL.
    if (-not [string]::IsNullOrEmpty($Branch)) {
        if (($Branch -notmatch '^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$') -or $Branch.StartsWith('-') -or $Branch.Contains('..')) {
            Write-Host "Sorry - `"$Branch`" is not a branch name I can download. Please check the name and try again."
            return $false
        }
    }
    $ProgressPreference = 'SilentlyContinue'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    }
    catch {
    }

    if ([string]::IsNullOrEmpty($env:LOCALAPPDATA) -or [string]::IsNullOrEmpty($env:APPDATA)) {
        Write-Host "Sorry - I could not find your user folders (LOCALAPPDATA/APPDATA are not set). Please file a bug report."
        return $false
    }

    $localRoot = Join-Path $env:LOCALAPPDATA "lovelylyrics"
    if ($env:LYL_APP_DIR) {
        $appDir = $env:LYL_APP_DIR
    }
    else {
        $appDir = Join-Path $localRoot "app"
    }
    if ($env:LYL_DATA_DIR) {
        $dataDir = $env:LYL_DATA_DIR
    }
    else {
        $dataDir = Join-Path $env:APPDATA "lovelylyrics"
    }
    if ($env:LYL_CACHE_DIR) {
        $cacheDir = $env:LYL_CACHE_DIR
    }
    else {
        $cacheDir = Join-Path $localRoot "cache"
    }
    if ($env:LYL_CONFIG_DIR) {
        $configDir = $env:LYL_CONFIG_DIR
    }
    else {
        $configDir = $dataDir
    }
    $binDir = Join-Path $localRoot "bin"
    $appHelperDir = Join-Path $appDir "helper"
    $logFile = Join-Path $cacheDir "helper.log"
    $venvDir = Join-Path $appDir "venv"
    $scriptsDir = Join-Path $venvDir "Scripts"
    $pythonExe = Join-Path $scriptsDir "python.exe"
    $pythonW = Join-Path $scriptsDir "pythonw.exe"
    $wrapperPath = Join-Path $appDir "run-helper.pyw"
    $paths = @{
        AppDir = $appDir
        DataDir = $dataDir
        CacheDir = $cacheDir
        ConfigDir = $configDir
        BinDir = $binDir
        AppHelperDir = $appHelperDir
        LogFile = $logFile
        VenvDir = $venvDir
        PythonExe = $pythonExe
        PythonW = $pythonW
        WrapperPath = $wrapperPath
    }
    $noService = $false
    if ($NoStart) {
        $noService = $true
    }
    if ($env:LYL_NO_SERVICE -eq '1') {
        $noService = $true
    }

    if ($Uninstall) {
        $lylCmd = Join-Path $binDir "lyly.cmd"
        $uninstallArgs = @()
        if ($Purge) {
            $uninstallArgs += "--purge"
        }
        if (Test-Path -LiteralPath $lylCmd -PathType Leaf) {
            Write-Host "Removing lovelylyrics..."
            try {
                if ($uninstallArgs.Count -gt 0) {
                    & $lylCmd uninstall $uninstallArgs
                }
                else {
                    & $lylCmd uninstall
                }
                return ($LASTEXITCODE -eq 0)
            }
            catch {
                Lyl-WriteDetail $_.Exception.Message
                Write-Host "Sorry - 'lyly uninstall' did not finish. Type 'lyly logs' for clues, then try again."
                return $false
            }
        }
        if (Test-Path -LiteralPath $pythonExe -PathType Leaf) {
            Write-Host "Removing lovelylyrics..."
            $oldPythonPath = $env:PYTHONPATH
            try {
                $env:PYTHONPATH = $appHelperDir
                if ($uninstallArgs.Count -gt 0) {
                    & $pythonExe -m lovelylyrics.cli uninstall $uninstallArgs
                }
                else {
                    & $pythonExe -m lovelylyrics.cli uninstall
                }
                $code = $LASTEXITCODE
                return ($code -eq 0)
            }
            catch {
                Lyl-WriteDetail $_.Exception.Message
                Write-Host "Sorry - uninstall did not finish. Please try 'lyly uninstall' again."
                return $false
            }
            finally {
                $env:PYTHONPATH = $oldPythonPath
            }
        }
        try {
            Write-Host "Removing lovelylyrics..."
            Lyl-StopExistingHelper -Paths $paths
            Lyl-RemoveWindowsService -Paths $paths
            Lyl-RemoveIfExists -Path $lylCmd
            Lyl-RemoveIfExists -Path $appDir -Recurse
            if ($Purge) {
                Lyl-RemoveIfExists -Path $dataDir -Recurse
                if ($configDir -ne $dataDir) {
                    Lyl-RemoveIfExists -Path $configDir -Recurse
                }
                Lyl-RemoveIfExists -Path $cacheDir -Recurse
            }
            Lyl-RemoveBinFromUserPath -BinDir $binDir
            if ($Purge) {
                Write-Host "Removed lovelylyrics and its saved data."
            }
            else {
                Write-Host "Removed lovelylyrics. Your saved lyrics and timing fixes stay in $dataDir"
            }
            return $true
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - removing lovelylyrics did not finish. Please try again."
            return $false
        }
    }

    $openAfterInstall = $false
    $installedVersionPath = Join-Path $appDir "VERSION"
    $installedLylyCmdPath = Join-Path $binDir "lyly.cmd"
    if ((Test-Path -LiteralPath $installedVersionPath -PathType Leaf) -and (Test-Path -LiteralPath $installedLylyCmdPath -PathType Leaf)) {
        $installedVersion = "dev"
        try {
            $installedText = Get-Content -LiteralPath $installedVersionPath -Raw
            if ($null -ne $installedText) {
                $firstInstalledLine = (([string]$installedText -split "`r?`n")[0]).Trim()
                if (-not [string]::IsNullOrEmpty($firstInstalledLine)) {
                    $installedVersion = $firstInstalledLine
                }
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
        }
        if ($env:LYL_REINSTALL -eq '0') {
            return (Lyl-OpenExistingInstall -Paths $paths -VersionText $installedVersion)
        }
        elseif ($env:LYL_REINSTALL -eq '1') {
            $openAfterInstall = $true
        }
        elseif (-not [string]::IsNullOrEmpty($Branch)) {
            # Asking for a branch already means: install it.
            $openAfterInstall = $true
        }
        elseif (-not [string]::IsNullOrEmpty($env:CI)) {
        }
        elseif (-not [string]::IsNullOrEmpty($env:LYL_SOURCE)) {
        }
        elseif (-not (Lyl-TestInteractiveSession)) {
        }
        else {
            Write-Host "lovelylyrics $installedVersion is already installed."
            Write-Host "1) Open it   2) Reinstall, then open it"
            $answer = ""
            try {
                $answer = Read-Host "Choose [1/2] (default 1)"
            }
            catch {
                $answer = ""
            }
            if ($null -eq $answer) {
                $answer = ""
            }
            if ($answer.Trim() -eq '2') {
                $openAfterInstall = $true
            }
            else {
                return (Lyl-OpenExistingInstall -Paths $paths -VersionText $installedVersion)
            }
        }
    }

    $tempBase = $env:TEMP
    if ([string]::IsNullOrEmpty($tempBase)) {
        $tempBase = [System.IO.Path]::GetTempPath()
    }
    $tempRoot = Join-Path $tempBase ("lovelylyrics-" + [guid]::NewGuid().ToString("N"))
    try {
        try {
            New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not make a temporary folder to work in. Please check your TEMP folder and try again."
            return $false
        }

        $localRoot2 = $null
        if (-not [string]::IsNullOrEmpty($script:LylScriptRoot)) {
            $resolvedLocal = Lyl-ResolveSourceRoot $script:LylScriptRoot
            if ($null -ne $resolvedLocal) {
                $localRoot2 = $resolvedLocal
            }
        }

        $sourceRoot = $null
        if ($env:LYL_SOURCE) {
            if (-not (Test-Path -LiteralPath $env:LYL_SOURCE -PathType Container)) {
                Write-Host "Sorry - LYL_SOURCE points at $($env:LYL_SOURCE), which is not a folder. Please fix it and try again."
                return $false
            }
            $sourceRoot = Lyl-ResolveSourceRoot $env:LYL_SOURCE
            if ($null -eq $sourceRoot) {
                Write-Host "Sorry - LYL_SOURCE does not look like a lovelylyrics folder. Please fix it and try again."
                return $false
            }
        }
        elseif ($env:LYL_DOWNLOAD) {
            Write-Host "Downloading lovelylyrics..."
            $archivePath = Join-Path $tempRoot "lovelylyrics.zip"
            $okDownload = Lyl-DownloadFile -Url $env:LYL_DOWNLOAD -OutFile $archivePath -FailMessage "I could not download lovelylyrics. Check your internet connection, then run the install command again."
            if (-not $okDownload) {
                return $false
            }
            $extractDir = Join-Path $tempRoot "extract"
            try {
                New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
                Expand-Archive -Path $archivePath -DestinationPath $extractDir -Force
            }
            catch {
                Lyl-WriteDetail $_.Exception.Message
                Write-Host "Sorry - that download did not look like a lovelylyrics archive. Please check the URL and try again."
                return $false
            }
            $sourceRoot = Lyl-ResolveSourceRoot $extractDir
            if ($null -eq $sourceRoot) {
                Write-Host "Sorry - that download did not contain lovelylyrics. Please check the URL and try again."
                return $false
            }
        }
        elseif (-not [string]::IsNullOrEmpty($Branch)) {
            Write-Host "Downloading the $Branch branch of lovelylyrics (about 60 MB, this can take a minute)..."
            $archivePath = Join-Path $tempRoot "lovelylyrics.zip"
            $okDownload = Lyl-DownloadFile -Url "$($script:LylRepoUrl)/archive/refs/heads/$Branch.zip" -OutFile $archivePath -FailMessage "I could not download the $Branch branch. Check the branch name and your internet connection, then try again."
            if (-not $okDownload) {
                return $false
            }
            $extractDir = Join-Path $tempRoot "extract"
            try {
                New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
                Expand-Archive -Path $archivePath -DestinationPath $extractDir -Force
            }
            catch {
                Lyl-WriteDetail $_.Exception.Message
                Write-Host "Sorry - the $Branch branch download looked broken. Please try again."
                return $false
            }
            $sourceRoot = Lyl-ResolveSourceRoot $extractDir
            if ($null -eq $sourceRoot) {
                Write-Host "Sorry - the $Branch branch did not contain lovelylyrics. Please check the branch name and try again."
                return $false
            }
            # The version says which branch.
            Set-Content -LiteralPath (Join-Path $sourceRoot "VERSION") -Value "$Branch branch" -Encoding Ascii
        }
        elseif ($null -ne $localRoot2) {
            $sourceRoot = $localRoot2
        }
        else {
            if ($env:LYL_VERSION) {
                $downloadUrl = "$($script:LylRepoUrl)/releases/download/$($env:LYL_VERSION)/lovelylyrics.zip"
            }
            else {
                $downloadUrl = "$($script:LylRepoUrl)/releases/latest/download/lovelylyrics.zip"
            }
            Write-Host "Downloading lovelylyrics (about 60 MB, this can take a minute)..."
            $archivePath = Join-Path $tempRoot "lovelylyrics.zip"
            $okDownload = Lyl-DownloadFile -Url $downloadUrl -OutFile $archivePath -FailMessage "I could not download lovelylyrics. Check your internet connection, then run the install command again."
            if (-not $okDownload) {
                return $false
            }
            $extractDir = Join-Path $tempRoot "extract"
            try {
                New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
                Expand-Archive -Path $archivePath -DestinationPath $extractDir -Force
            }
            catch {
                Lyl-WriteDetail $_.Exception.Message
                Write-Host "Sorry - that download did not look like a lovelylyrics archive. Please run the install command again."
                return $false
            }
            $sourceRoot = Lyl-ResolveSourceRoot $extractDir
            if ($null -eq $sourceRoot) {
                Write-Host "Sorry - that download did not contain lovelylyrics. Please run the install command again."
                return $false
            }
        }

        $webIndex = Join-Path (Join-Path $sourceRoot "web") "index.html"
        if (-not (Test-Path -LiteralPath $webIndex -PathType Leaf)) {
            Write-Host "Sorry - the lovelylyrics files look incomplete. Please run the install command again."
            return $false
        }

        try {
            New-Item -ItemType Directory -Force -Path $appDir | Out-Null
            New-Item -ItemType Directory -Force -Path $binDir | Out-Null
            New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
            New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not create the lovelylyrics folders. Please check the disk space and try again."
            return $false
        }

        if (-not $noService) {
            Lyl-StopExistingHelper -Paths $paths
        }

        try {
            $oldNames = @("helper", "web", "packaging", "bridge", "lovelylyrics", "lovelylyrics-helper", "lyricBridge")
            foreach ($oldName in $oldNames) {
                $oldPath = Join-Path $appDir $oldName
                Lyl-RemoveIfExists -Path $oldPath -Recurse
            }
            $appBinDir = Join-Path $appDir "bin"
            New-Item -ItemType Directory -Force -Path $appBinDir | Out-Null
            $oldBridge = Join-Path $appBinDir "lyricBridge"
            Lyl-RemoveIfExists -Path $oldBridge
            Copy-Item -LiteralPath (Join-Path $sourceRoot "helper") -Destination $appHelperDir -Recurse -Force
            $webDest = Join-Path $appDir "web"
            Copy-Item -LiteralPath (Join-Path $sourceRoot "web") -Destination $webDest -Recurse -Force
            $packagingDest = Join-Path $appDir "packaging"
            $packagingSrc = Join-Path $sourceRoot "packaging"
            if (Test-Path -LiteralPath $packagingSrc -PathType Container) {
                Copy-Item -LiteralPath $packagingSrc -Destination $packagingDest -Recurse -Force
            }
            $bridgeSrc = Join-Path $sourceRoot "bridge"
            $bridgeDest = Join-Path $appDir "bridge"
            if (Test-Path -LiteralPath $bridgeSrc -PathType Container) {
                Copy-Item -LiteralPath $bridgeSrc -Destination $bridgeDest -Recurse -Force
            }
            $docNames = @("LICENSE", "README.md", "CREDITS.md", "SECURITY.md")
            foreach ($docName in $docNames) {
                $docSrc = Join-Path $sourceRoot $docName
                if (Test-Path -LiteralPath $docSrc -PathType Leaf) {
                    Copy-Item -LiteralPath $docSrc -Destination $appDir -Force
                }
            }
            $cacheDirs = @(Get-ChildItem -LiteralPath $appHelperDir -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue)
            $cacheDirs += @(Get-ChildItem -LiteralPath $webDest -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue)
            foreach ($cacheFound in $cacheDirs) {
                Remove-Item -LiteralPath $cacheFound.FullName -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - copying the lovelylyrics files failed. Please check the disk space and try again."
            return $false
        }

        Write-Host "Setting up Python (one time, ~30 MB)..."
        if (-not [Environment]::Is64BitOperatingSystem) {
            Write-Host "Sorry - lovelylyrics needs a 64-bit version of Windows."
            return $false
        }
        $arch = "x86_64"
        if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") {
            $arch = "aarch64"
        }
        elseif ($env:PROCESSOR_ARCHITEW6432 -eq "ARM64") {
            $arch = "aarch64"
        }
        $uvVersion = "0.8.22"
        $uvAsset = "uv-$arch-pc-windows-msvc.zip"
        $uvHashes = @{
            "uv-x86_64-pc-windows-msvc.zip" = "5049375aa2a5162f132b2c1cb992e25d42d47d934cab8c174dbe6f60973dcc12"
            "uv-aarch64-pc-windows-msvc.zip" = "dbb3a5bd06d20c9ab8bb9a79c7c4fb5832ca1c7ba5f231a020bc92e5a3c6dcf4"
        }
        $uvBase = "https://github.com/astral-sh/uv/releases/download/$uvVersion"
        $uvZip = Join-Path $tempRoot $uvAsset
        $okUv = Lyl-DownloadFile -Url "$uvBase/$uvAsset" -OutFile $uvZip -FailMessage "I could not download the Python setup tool. Check your internet connection, then run the install command again."
        if (-not $okUv) {
            return $false
        }
        $uvShaPath = Join-Path $tempRoot ($uvAsset + ".sha256")
        $okUvSha = Lyl-DownloadFile -Url "$uvBase/$uvAsset.sha256" -OutFile $uvShaPath -FailMessage "I could not download the Python setup tool's safety check file. Check your internet connection, then run the install command again."
        if (-not $okUvSha) {
            return $false
        }
        $publishedHash = ""
        $actualHash = ""
        try {
            $publishedText = Get-Content -LiteralPath $uvShaPath -Raw
            $publishedHash = (($publishedText.Trim() -split '\s+')[0]).Trim()
            $actualHash = (Get-FileHash -LiteralPath $uvZip -Algorithm SHA256).Hash.ToLowerInvariant()
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not check the Python setup tool download. Please run the install command again."
            return $false
        }
        $expectedHash = $uvHashes[$uvAsset]
        if ($actualHash -ne $publishedHash -or ($expectedHash -and $actualHash -ne $expectedHash)) {
            Write-Host "Sorry - the Python setup tool download did not pass its safety check, so I stopped. Please run the install command again."
            return $false
        }
        $uvExe = $null
        try {
            $uvExtractDir = Join-Path $tempRoot "uvx"
            New-Item -ItemType Directory -Force -Path $uvExtractDir | Out-Null
            Expand-Archive -Path $uvZip -DestinationPath $uvExtractDir -Force
            $foundUv = Get-ChildItem -LiteralPath $uvExtractDir -Recurse -Filter "uv.exe" | Select-Object -First 1
            if ($null -eq $foundUv) {
                throw "uv.exe not found in the downloaded archive"
            }
            $uvExe = Join-Path $appDir "bin\uv.exe"
            $uvExeDir = Split-Path -Parent $uvExe
            New-Item -ItemType Directory -Force -Path $uvExeDir | Out-Null
            Copy-Item -LiteralPath $foundUv.FullName -Destination $uvExe -Force
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - the Python setup tool download looked broken. Please run the install command again."
            return $false
        }

        try {
            Lyl-RemoveIfExists -Path $venvDir -Recurse
            # Keep Python inside the app folder (removed by lyly uninstall) and uv's download
            # cache in the temporary folder (removed when this script ends).
            $env:UV_PYTHON_INSTALL_DIR = Join-Path $appDir "python-runtime"
            $env:UV_CACHE_DIR = Join-Path $tempRoot "uv-cache"
            & $uvExe venv --python 3.12 $venvDir
            if ($LASTEXITCODE -ne 0) {
                throw "uv venv failed with exit code $LASTEXITCODE"
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not set up Python. The message above may help; then run the install command again."
            return $false
        }
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
            Write-Host "Sorry - the Python setup didn't produce a working Python. Please run the install command again."
            return $false
        }

        Write-Host "Getting the Windows music parts..."
        $winrtVersion = "2.2.0"
        $winrtPackages = @(
            "winrt-runtime==$winrtVersion",
            "winrt-Windows.Media.Control==$winrtVersion",
            "winrt-Windows.Foundation==$winrtVersion",
            "winrt-Windows.Foundation.Collections==$winrtVersion",
            "winrt-Windows.Storage.Streams==$winrtVersion"
        )
        try {
            & $uvExe pip install --python $pythonExe $winrtPackages
            if ($LASTEXITCODE -ne 0) {
                throw "uv pip install failed with exit code $LASTEXITCODE"
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not install the Windows music parts. Check your internet connection, then run the install command again."
            return $false
        }

        $versionText = "dev"
        try {
            $versionSrc = Join-Path $sourceRoot "VERSION"
            if (Test-Path -LiteralPath $versionSrc -PathType Leaf) {
                $versionContent = Get-Content -LiteralPath $versionSrc -Raw
                $firstLine = (($versionContent -split "`r?`n")[0]).Trim()
                if (-not [string]::IsNullOrEmpty($firstLine)) {
                    $versionText = $firstLine
                }
            }
            elseif (Get-Command git -ErrorAction SilentlyContinue) {
                $gitVersion = & git -C $sourceRoot describe --tags --always 2>$null
                if ($LASTEXITCODE -eq 0 -and $gitVersion) {
                    $versionText = ([string]$gitVersion).Trim()
                }
            }
            Set-Content -LiteralPath (Join-Path $appDir "VERSION") -Value $versionText -Encoding Ascii
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not write the version file. Please try again."
            return $false
        }

        # A leftover marker from an unfinished "lyly uninstall" would make lyly.cmd delete this install.
        Lyl-RemoveIfExists -Path (Join-Path (Split-Path -Parent $binDir) "uninstall-pending")

        try {
            $lylDest = Join-Path $binDir "lyly.cmd"
            $lylSrc = Join-Path (Join-Path $sourceRoot "packaging") "lyly.cmd"
            if (Test-Path -LiteralPath $lylSrc -PathType Leaf) {
                Copy-Item -LiteralPath $lylSrc -Destination $lylDest -Force
            }
            else {
                $lylText = @'
@echo off
rem lovelylyrics command (Windows).
setlocal
set "PYTHONPATH=%LOCALAPPDATA%\lovelylyrics\app\helper"
"%LOCALAPPDATA%\lovelylyrics\app\venv\Scripts\python.exe" -m lovelylyrics.cli %*
endlocal & exit /b %ERRORLEVEL%
'@
                Set-Content -LiteralPath $lylDest -Value $lylText -Encoding Ascii
            }
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not install the lyly command. Please try again."
            return $false
        }

        # The command used to be called lyl: remove the old wrapper.
        Lyl-RemoveIfExists -Path (Join-Path $binDir "lyl.cmd")
        Lyl-AddBinToUserPath -BinDir $binDir

        try {
            Lyl-WriteRunWrapper -Paths $paths
        }
        catch {
            Lyl-WriteDetail $_.Exception.Message
            Write-Host "Sorry - I could not set up the background starter. Please try again."
            return $false
        }

        $port = Lyl-GetPort -ConfigDir $configDir

        if ($noService) {
            Write-Host "Done! lovelylyrics $versionText is installed (not started, as requested)."
            Write-Host "Type lyly to open it. (Open a new PowerShell window first if lyly is not found.)"
            return $true
        }

        Write-Host "Starting in the background..."
        $serviceOk = Lyl-InstallWindowsService -Paths $paths -PythonW $pythonW -WrapperPath $wrapperPath
        if (Lyl-WaitForHelper -Port $port) {
            Write-Host ""
            Write-Host "Done! Type lyly to open it."
            Write-Host "lovelylyrics $versionText is installed and running in the background."
            Write-Host "Type lyly help to see the other commands."
            if ($openAfterInstall -and -not $noService) {
                $openedAfter = Lyl-InvokeInstalledLyly -Paths $paths -Arguments @("open")
                $openedAfterOut = ([string]$openedAfter["Output"]).Trim()
                if (-not [string]::IsNullOrEmpty($openedAfterOut)) {
                    Write-Host $openedAfterOut
                }
            }
            return $true
        }
        Write-Host "Sorry - lovelylyrics $versionText is installed, but it didn't start answering within 15 seconds. Type 'lyly logs' in a new PowerShell window (the log file is $logFile)."
        if (-not $serviceOk) {
            Write-Host "You can also try typing 'lyly start' in a new PowerShell window."
        }
        return $false
    }
    catch {
        Lyl-WriteDetail $_.Exception.Message
        Write-Host "Sorry - something went wrong while installing. Please run the install command again; if it keeps happening, file a bug report."
        return $false
    }
    finally {
        try {
            if (Test-Path -LiteralPath $tempRoot) {
                Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
        }
    }
}

$installOk = Invoke-LylInstallerMain -Uninstall:$Uninstall -Purge:$Purge -NoStart:$NoStart -Branch $Branch
if ((-not $installOk) -and (-not [string]::IsNullOrEmpty($script:LylScriptRoot))) {
    exit 1
}
