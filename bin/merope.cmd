@echo off
rem merope CLI shim (Windows): add merope\bin to PATH, then `merope discover telegram`
set "PYTHONIOENCODING=utf-8"
pushd "%~dp0.."
".venv\Scripts\python.exe" -m merope.cli %*
set rc=%ERRORLEVEL%
popd
exit /b %rc%
