@echo off
rem SceneScope command line - what AI agents (Claude Code, Antigravity, Gemini CLI) run.
rem   scenescope.bat analyze VIDEO          scenescope.bat frames FOLDER --scene 12
rem   scenescope.bat describe FOLDER --batch FILE      scenescope.bat zoom FOLDER --scenes 12-18
rem   scenescope.bat info FOLDER             scenescope.bat doctor
rem With no arguments it opens the app and keeps its log in this window.
setlocal
set "PYTHONPATH=%~dp0"
"%~dp0.venv\Scripts\python.exe" -X utf8 -m scenescope %*
exit /b %errorlevel%
