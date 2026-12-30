@echo off
rem FrameK quick launcher (source checkout, Windows + Python 3.10 x64)
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python -m framek %*
if errorlevel 1 (
  echo.
  echo FrameK exited with an error. Check that requirements are installed:
  echo     python -m pip install -r requirements.txt
  pause
)
endlocal
