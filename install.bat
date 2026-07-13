@echo off
setlocal EnableExtensions
title QC Traveller Generator - Installer

REM ----- Where the app is installed, and where it comes from -----
set "REPO=https://github.com/shane-o-c/qc-traveller-generator.git"
set "APPDIR=%LOCALAPPDATA%\QCTravellerGenerator"

REM ----- Python it will fetch if none is found (per-user, no admin) -----
set "PYVER=3.14.6"
set "PYARCH=amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PYARCH=arm64"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-%PYARCH%.exe"
REM PYDIR must match PYVER's minor version (3.14 -> Python314). Update both
REM together if you bump PYVER.
set "PYDIR=%LOCALAPPDATA%\Programs\Python\Python314"

echo ==================================================
echo    QC Traveller Generator - Installer / Updater
echo ==================================================
echo.
echo This installs or updates the app straight from GitHub.
echo.

REM --- Find Git (needed to download and update the app) ---
call :find_git
if not defined GITEXE (
  echo Git was not found on this PC. It's needed to install and update the app.
  echo.
  choice /C YN /M "Install Git now with winget"
  if errorlevel 2 goto :nogit
  winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
  call :find_git
  if not defined GITEXE goto :nogit
)
echo Using Git:
"%GITEXE%" --version
echo.

REM --- Find a usable Python (>=3.9). Sets PYEXE to a full path if found. ---
call :find_python
if not defined PYEXE (
  echo Python 3.9 or newer was not found on this PC.
  echo.
  choice /C YN /M "Download and install Python now (per-user, no admin needed)"
  if errorlevel 2 goto :nopython
  call :install_python
  call :find_python
  if not defined PYEXE (
    echo ERROR: Python still isn't available after the install attempt.
    goto :fail
  )
)
echo Using Python:
"%PYEXE%" --version
echo.

REM --- Get the app from GitHub. If already a git checkout, just pull. Else
REM     convert the folder into one in place (init + fetch + reset) rather
REM     than rmdir+clone, which races with Windows releasing the folder. ---
echo A GitHub sign-in window may appear the first time - approve it.
if exist "%APPDIR%\.git" (
  echo Updating the app from GitHub...
  "%GITEXE%" -C "%APPDIR%" pull --ff-only
) else (
  echo Linking this install to GitHub and fetching the latest version...
  if not exist "%APPDIR%" mkdir "%APPDIR%"
  "%GITEXE%" -C "%APPDIR%" init -b main
  "%GITEXE%" -C "%APPDIR%" remote remove origin 2>nul
  "%GITEXE%" -C "%APPDIR%" remote add origin "%REPO%"
  "%GITEXE%" -C "%APPDIR%" fetch origin
  "%GITEXE%" -C "%APPDIR%" clean -fd
  "%GITEXE%" -C "%APPDIR%" reset --hard origin/main
  "%GITEXE%" -C "%APPDIR%" branch --set-upstream-to=origin/main main
)

REM Verify we really have the code (a stale leftover file must not look like success)
"%GITEXE%" -C "%APPDIR%" rev-parse HEAD >nul 2>&1
if errorlevel 1 (
  echo ERROR: could not download the app from GitHub. Check your internet
  echo connection and that your GitHub account has access to the repo,
  echo then run this installer again.
  goto :fail
)
echo.

REM --- Install required Python packages ---
echo Installing required packages (reportlab, tkinterdnd2, sv-ttk)...
"%PYEXE%" -m pip install --user --upgrade reportlab tkinterdnd2 sv-ttk
if errorlevel 1 (
  echo ERROR: Could not install the Python packages. Check your internet
  echo connection and try again.
  goto :fail
)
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
echo    A "QC Traveller Generator" shortcut is on your
echo    Desktop and in the Start Menu. Use the Update
echo    button in the app to get future updates.
echo ==================================================
echo.

choice /C YN /M "Launch QC Traveller Generator now"
if errorlevel 2 goto :end
start "" "%PYW%" "%APPDIR%\qc_traveller_app.py"
goto :end


REM ============================ subroutines ============================

:find_git
set "GITEXE="
for /f "delims=" %%i in ('where git 2^>nul') do if not defined GITEXE set "GITEXE=%%i"
goto :eof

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

:nogit
echo.
echo Git is required. Install it from https://git-scm.com/download/win
echo then run this installer again.
goto :fail

:nopython
echo.
echo Install Python 3.9+ from https://www.python.org/downloads/
echo Remember to tick "Add python.exe to PATH", then run this installer again.
goto :fail

:fail
echo.
echo Installation did not complete. See the message above.

:end
echo.
pause
endlocal
