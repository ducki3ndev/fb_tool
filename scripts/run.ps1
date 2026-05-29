$ErrorActionPreference = "Stop"

if (Test-Path ".venv\Scripts\python.exe") {
	$PythonExe = ".venv\Scripts\python.exe"
} elseif (Test-Path "venv\Scripts\python.exe") {
	$PythonExe = "venv\Scripts\python.exe"
} else {
	throw "Không tìm thấy Python trong môi trường ảo. Hãy chạy bootstrap.ps1 trước."
}

& $PythonExe main.py
