@echo off
rem Opens SceneScope as its own window. It quits by itself a minute or two after you close the window.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo SceneScope is not installed yet - running setup first.
  call "%~dp0setup.bat"
  if errorlevel 1 exit /b 1
)
set "PYTHONPATH=%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" -m scenescope serve --auto-exit
