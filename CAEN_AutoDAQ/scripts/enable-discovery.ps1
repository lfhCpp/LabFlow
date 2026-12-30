$ErrorActionPreference="Stop"
$folder=Join-Path $env:LOCALAPPDATA "LabFlow\Discovery"
if (!(Test-Path "$folder\Scripts\python.exe")) {
    py -3 -m venv $folder
}
& "$folder\Scripts\python.exe" -m pip install "zeroconf>=0.145,<1" ifaddr
exit $LASTEXITCODE
