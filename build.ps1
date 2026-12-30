# Build Ranger on Windows. Run from the project root in PowerShell.
$ErrorActionPreference = "Stop"

function Check { if ($LASTEXITCODE -ne 0) { throw "Previous step failed." } }

python -m venv build-env; Check
$py = ".\build-env\Scripts\python.exe"
& $py -m pip install -r requirements.txt pyinstaller; Check
& $py -m unittest test_gui; Check

# --uac-admin is left out on purpose: run as administrator only when you need those sensors.
& $py -m PyInstaller --noconfirm --clean --windowed --onedir --name Ranger --uac-admin `
    --collect-submodules core --hidden-import wmi --hidden-import clr `
    --add-data "libs;libs" --add-data "gui/assets;gui/assets" --icon gui/assets/icon.ico `
    main.py; Check

& $py -m pip freeze | Out-File -Encoding utf8 dist\Ranger\build-versions.txt
Write-Host "Built dist\Ranger\Ranger.exe"
Write-Host "Copy windows_events.db and monitoring.db next to Ranger.exe if you want stored history."
