@echo off
setlocal
cd /d "%~dp0" || goto :failed

set "VENV=%LOCALAPPDATA%\RobotSorter\venv"
set "PYTHON=%VENV%\Scripts\python.exe"
if not exist "%PYTHON%" (
    py -3.11 -m venv "%VENV%" || goto :failed
)
if /i "%~1"=="setup" goto :setup
"%PYTHON%" -c "from pathlib import Path; import sys; cached = Path(sys.executable).parent.parent / 'requirements-robot.txt'; sys.exit(not (cached.is_file() and cached.read_bytes() == Path('requirements-robot.txt').read_bytes()))"
if not errorlevel 1 goto :start

:setup
"%PYTHON%" -m pip install -r "requirements-robot.txt" || goto :failed
copy /y "requirements-robot.txt" "%VENV%\requirements-robot.txt" >nul || goto :failed

:start
"%PYTHON%" "skripte\bench_ui.py" || goto :failed
exit /b 0

:failed
echo Start fehlgeschlagen. Python 3.11 und die Ausgabe oben pruefen.
pause
exit /b 1
