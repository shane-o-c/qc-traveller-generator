@echo off
setlocal EnableExtensions
title QC Traveller Generator - Installer

REM ----- Python it will fetch if none is found (per-user, no admin) -----
set "PYVER=3.14.6"
set "PYARCH=amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PYARCH=arm64"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-%PYARCH%.exe"
REM PYDIR must match PYVER's minor version (3.14 -> Python314). Update both
REM together if you bump PYVER.
set "PYDIR=%LOCALAPPDATA%\Programs\Python\Python314"

echo ==================================================
echo    QC Traveller Generator - Installer
echo ==================================================
echo.

REM --- Files to install live next to this script ---
set "SRC=%~dp0"
if not exist "%SRC%qc_traveller_app.py" (
  echo ERROR: qc_traveller_app.py was not found next to this installer.
  echo Keep install.bat in the same folder as the app files and try again.
  goto :fail
)

REM --- Find a usable Python (>=3.9). Sets PYEXE to a full path if found. ---
call :find_python
if not defined PYEXE (
  echo Python 3.9 or newer was not found on this PC.
  echo.
  choice /C YN /M "Download and install Python now (per-user, no admin needed)"
  if errorlevel 2 (
    echo.
    echo No problem. Install Python 3.9+ yourself from
    echo     https://www.python.org/downloads/
    echo Remember to tick "Add python.exe to PATH", then re-run this installer.
    goto :fail
  )
  call :install_python
  call :find_python
  if not defined PYEXE (
    echo ERROR: Python still isn't available after the install attempt.
    echo Please install it manually from https://www.python.org/downloads/
    echo and re-run this installer.
    goto :fail
  )
)

echo Using Python:
"%PYEXE%" --version
echo.

REM --- Install required packages ---
echo Installing PDF engine (reportlab)...
"%PYEXE%" -m pip install --user --upgrade reportlab
if errorlevel 1 (
  echo ERROR: Could not install reportlab. Check your internet connection
  echo and try again.
  goto :fail
)
echo Installing drag-and-drop support (tkinterdnd2)...
"%PYEXE%" -m pip install --user --upgrade tkinterdnd2
if errorlevel 1 (
  echo NOTE: Could not install tkinterdnd2; the app will still run but you'll
  echo       need to use the Browse button instead of drag-and-drop. Continuing...
)
echo Installing the modern theme (sv-ttk)...
"%PYEXE%" -m pip install --user --upgrade sv-ttk
if errorlevel 1 (
  echo NOTE: Could not install sv-ttk; the app will still run with the
  echo       standard Windows look. Continuing...
)
echo.

REM --- Copy the app to a stable per-user location ---
set "APPDIR=%LOCALAPPDATA%\QCTravellerGenerator"
echo Installing the app to:
echo     %APPDIR%
if not exist "%APPDIR%" mkdir "%APPDIR%"
copy /y "%SRC%qc_traveller_app.py" "%APPDIR%\" >nul
copy /y "%SRC%qc_traveller.py" "%APPDIR%\" >nul
if exist "%SRC%duggan_logo.png" copy /y "%SRC%duggan_logo.png" "%APPDIR%\" >nul
if exist "%SRC%app_icon.ico" copy /y "%SRC%app_icon.ico" "%APPDIR%\" >nul
if exist "%SRC%app_icon.png" copy /y "%SRC%app_icon.png" "%APPDIR%\" >nul
if exist "%SRC%README.md" copy /y "%SRC%README.md" "%APPDIR%\" >nul
echo.

REM --- pythonw.exe (sibling of python.exe) opens the app with no console ---
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PYEXE%"

REM --- Pick the shortcut icon (app icon if present, else pythonw) ---
set "ICON=%PYW%"
if exist "%APPDIR%\app_icon.ico" set "ICON=%APPDIR%\app_icon.ico"

REM --- Create Desktop and Start Menu shortcuts ---
echo Creating shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; foreach($d in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){ $lnk=$ws.CreateShortcut((Join-Path $d 'QC Traveller Generator.lnk')); $lnk.TargetPath=$env:PYW; $lnk.Arguments='\"'+$env:APPDIR+'\qc_traveller_app.py\"'; $lnk.WorkingDirectory=$env:APPDIR; $lnk.IconLocation=$env:ICON; $lnk.Save() }"
echo.

echo ==================================================
echo    Done!
echo    A "QC Traveller Generator" shortcut is now on
echo    your Desktop and in the Start Menu.
echo ==================================================
echo.

choice /C YN /M "Launch QC Traveller Generator now"
if errorlevel 2 goto :end
start "" "%PYW%" "%APPDIR%\qc_traveller_app.py"
goto :end


REM ============================ subroutines ============================

:find_python
REM Resolve a Python >=3.9 into PYEXE (full path to python.exe), else clear it.
set "PYEXE="
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if not defined PYEXE for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if not defined PYEXE if exist "%PYDIR%\python.exe" set "PYEXE=%PYDIR%\python.exe"
if not defined PYEXE goto :eof
"%PYEXE%" -c "import sys;sys.exit(0 if sys.version_info>=(3,9) else 1)" 2>nul
if errorlevel 1 set "PYEXE="
goto :eof

:install_python
echo.
echo Downloading Python %PYVER% (%PYARCH%)...
set "PYINST=%TEMP%\python-%PYVER%-%PYARCH%.exe"
where curl >nul 2>&1
if %errorlevel%==0 (
  curl -L -o "%PYINST%" "%PYURL%"
) else (
  powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%PYURL%' -OutFile '%PYINST%' } catch { exit 1 }"
)
if not exist "%PYINST%" (
  echo ERROR: Could not download Python. Check your internet connection.
  goto :eof
)
echo Installing Python %PYVER% (this can take a minute)...
start /wait "" "%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1
del "%PYINST%" >nul 2>&1
goto :eof

:fail
echo.
echo Installation did not complete. See the message above.
set "FAILED=1"

:end
echo.
pause
endlocal
