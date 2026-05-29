$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot
Set-Location ..

if (-not (Test-Path ".venv") -and -not (Test-Path "venv")) {
    py -3 -m venv .venv
}

if (Test-Path ".venv\Scripts\python.exe") {
    $PythonExe = ".venv\Scripts\python.exe"
} elseif (Test-Path "venv\Scripts\python.exe") {
    $PythonExe = "venv\Scripts\python.exe"
} else {
    throw "Python not found in the virtual environment. Run bootstrap.ps1 again to create it."
}

& $PythonExe -m pip install --upgrade pip
& $PythonExe -m pip install -r requirements.txt

function Get-LatestScrcpyAssetUrl {
    $headers = @{ "User-Agent" = "Mozilla/5.0" }
    $release = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/Genymobile/scrcpy/releases/latest"
    $asset = $release.assets | Where-Object { $_.name -match '^scrcpy-win64.*\.zip$' } | Select-Object -First 1
    if (-not $asset) {
        throw "Could not find a win64 scrcpy zip in the latest release."
    }
    return $asset.browser_download_url
}

function Install-Scrcpy {
    $toolsDir = Join-Path $PWD "tools"
    $scrcpyDir = Join-Path $toolsDir "scrcpy"
    $marker = Join-Path $scrcpyDir "scrcpy.exe"

    if (Test-Path $marker) {
        Write-Host "scrcpy already exists: $marker"
        return
    }

    New-Item -ItemType Directory -Force -Path $scrcpyDir | Out-Null
    $zipPath = Join-Path $env:TEMP "scrcpy-win64.zip"
    $downloadUrl = Get-LatestScrcpyAssetUrl
    Write-Host "Downloading scrcpy from $downloadUrl"
    Invoke-WebRequest -Headers @{ "User-Agent" = "Mozilla/5.0" } -Uri $downloadUrl -OutFile $zipPath
    Expand-Archive -Path $zipPath -DestinationPath $scrcpyDir -Force
    Remove-Item $zipPath -Force -ErrorAction SilentlyContinue

    $exe = Get-ChildItem -Path $scrcpyDir -Filter scrcpy.exe -Recurse | Select-Object -First 1
    if (-not $exe) {
        throw "Downloaded scrcpy but could not find scrcpy.exe after extraction."
    }
    Write-Host "scrcpy installed at $($exe.FullName)"
}

Install-Scrcpy
