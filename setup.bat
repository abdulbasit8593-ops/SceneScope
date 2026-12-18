@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title SceneScope setup
echo.
echo   SceneScope setup
echo   ----------------
echo   Installs everything SceneScope needs into this folder (.venv). The first run takes 5-20 minutes
echo   (PyTorch and the AI models are large downloads). Run it again any time to repair or update.
echo.

rem ------------------------------------------------------------------ 1. Python 3.12 (3.10 - 3.13 work)
set "PY="
for %%V in (3.12 3.11 3.13 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1
    if !errorlevel! equ 0 set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1
  if !errorlevel! equ 0 set "PY=python"
)
if not defined PY (
  echo   PROBLEM: Python 3.10 to 3.13 is needed and was not found.
  echo       Install Python 3.12 from https://www.python.org/downloads/windows/
  echo       and tick "Add python.exe to PATH", then run setup.bat again.
  goto :fail
)
for /f "delims=" %%P in ('%PY% -c "import sys; print(sys.version.split()[0])"') do echo   Python %%P found.

rem ------------------------------------------------------------------ 2. ffmpeg
where ffmpeg >nul 2>&1
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" (
    echo   ffmpeg found.
  ) else (
    echo   ffmpeg is missing - installing it with winget ...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    if errorlevel 1 echo   PROBLEM: Could not install ffmpeg automatically. Install it yourself: winget install Gyan.FFmpeg
  )
) else (
  echo   ffmpeg found.
)

rem ------------------------------------------------------------------ 3. Python environment
if not exist ".venv\Scripts\python.exe" (
  echo   Creating the Python environment in .venv ...
  !PY! -m venv .venv
  if errorlevel 1 goto :fail
)
set "VPY=%CD%\.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip wheel setuptools --quiet --disable-pip-version-check
if errorlevel 1 goto :fail

rem ------------------------------------------------------------------ 4. PyTorch + ONNX Runtime for this PC
set "DRV=0"
set "GPU=no NVIDIA GPU"
for /f "tokens=1 delims=." %%D in ('nvidia-smi --query-gpu^=driver_version --format^=csv^,noheader 2^>nul') do set "DRV=%%D"
for /f "delims=" %%G in ('nvidia-smi --query-gpu^=name --format^=csv^,noheader 2^>nul') do set "GPU=%%G"
if !DRV! GEQ 580 (
  set "TAG=cu130"
  set "ORT=onnxruntime-gpu>=1.27"
  set "MODE=GPU, CUDA 13"
) else if !DRV! GEQ 528 (
  set "TAG=cu126"
  set "ORT=onnxruntime-gpu==1.20.2"
  set "MODE=GPU, CUDA 12 - update the NVIDIA driver to 580+ and run setup again for the newest build"
) else (
  set "TAG=cpu"
  set "ORT=onnxruntime"
  set "MODE=CPU only - no NVIDIA driver found"
)
echo   !GPU!, driver !DRV!: !MODE!

"%VPY%" -c "import sys, torch; sys.exit(0 if torch.__version__.endswith('+' + sys.argv[1]) else 1)" !TAG! >nul 2>&1
if errorlevel 1 (
  echo   Installing PyTorch !TAG! - about 2.5 GB for the GPU build ...
  "%VPY%" -m pip uninstall -y torch torchvision >nul 2>&1
  "%VPY%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/!TAG! --disable-pip-version-check
  if errorlevel 1 goto :fail
) else (
  echo   PyTorch !TAG! already installed.
)

if "!ORT:~0,15!"=="onnxruntime-gpu" (set "ORT_OTHER=onnxruntime") else (set "ORT_OTHER=onnxruntime-gpu")
"%VPY%" -m pip show !ORT_OTHER! >nul 2>&1
if not errorlevel 1 "%VPY%" -m pip uninstall -y onnxruntime onnxruntime-gpu >nul 2>&1
echo   Installing ONNX Runtime (!ORT!) ...
"%VPY%" -m pip install "!ORT!" --disable-pip-version-check
if errorlevel 1 goto :fail

rem ------------------------------------------------------------------ 5. everything else
echo   Installing the other packages ...
"%VPY%" -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 goto :fail

echo.
echo   Downloading the AI models - about 5 to 7 GB with the cut-out models, only once ...
set "PYTHONPATH=%CD%"
"%VPY%" -X utf8 -m scenescope prefetch
if errorlevel 1 echo   PROBLEM: The model download did not finish - SceneScope will try again when it first needs them.

rem ------------------------------------------------------------------ 6. SCENESCOPE_HOME and desktop shortcut
setx SCENESCOPE_HOME "%CD%" >nul 2>&1
if not errorlevel 1 echo   SCENESCOPE_HOME = %CD%  (AI agents find SceneScope with it; restart them once)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\SceneScope.lnk'); $s.TargetPath='%CD%\start.bat'; $s.WorkingDirectory='%CD%'; $s.IconLocation='%CD%\scenescope\assets\scenescope.ico'; $s.WindowStyle=7; $s.Description='SceneScope'; $s.Save()" >nul 2>&1
if not errorlevel 1 echo   Desktop shortcut "SceneScope" created.

echo.
"%VPY%" -X utf8 -m scenescope doctor
echo.
echo   Done. Open SceneScope with the desktop shortcut (or start.bat).
echo   AI agents run:  "%CD%\scenescope.bat"
echo.
pause
exit /b 0

:fail
echo.
echo   PROBLEM: Setup did not finish. The error is above. Fix it, then run setup.bat again.
echo.
pause
exit /b 1
