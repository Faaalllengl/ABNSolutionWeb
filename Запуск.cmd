@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo Python 3 was not found. Install Python 3.10 or newer and try again.
pause
exit /b 1

:use_py
set "PYTHON_LAUNCHER=py -3"
goto prepare

:use_python
set "PYTHON_LAUNCHER=python"

:prepare
%PYTHON_LAUNCHER% -c "import openpyxl, pdfplumber, docx" >nul 2>nul
if errorlevel 1 (
    echo Installing project dependencies from requirements.txt...
    %PYTHON_LAUNCHER% -m pip install -r requirements.txt
    if errorlevel 1 goto dependency_error
)

%PYTHON_LAUNCHER% server.py
if errorlevel 1 goto server_error
exit /b 0

:dependency_error
echo Dependency installation failed. Check Python and internet access, then run this file again.
pause
exit /b 1

:server_error
echo The server stopped with an error. See the message above.
pause
exit /b 1
