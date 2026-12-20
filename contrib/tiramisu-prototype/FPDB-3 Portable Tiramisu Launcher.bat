@echo off
setlocal EnableDelayedExpansion
title FPDB-3 Portable Tiramisu Launcher

:: 1. Auto-create Desktop shortcut on first run (only if missing)
set "BAT_TARGET=%~f0"
set "BAT_DIR=%~dp0"
set "ICON_FILE="
if exist "%~dp0launcher Files\Tiramisu.ico" (
    set "ICON_FILE=%~dp0launcher Files\Tiramisu.ico"
) else if exist "%~dp0Tiramisu.ico" (
    set "ICON_FILE=%~dp0Tiramisu.ico"
) else if exist "%USERPROFILE%\Desktop\FPDB\Tiramisu.ico" (
    set "ICON_FILE=%USERPROFILE%\Desktop\FPDB\Tiramisu.ico"
)

powershell -NoProfile -Command "$desk = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desk 'FPDB-3 Portable Tiramisu Launcher.lnk'; if (-not (Test-Path $lnk)) { $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut($lnk); $s.TargetPath = $env:BAT_TARGET; $s.WorkingDirectory = $env:BAT_DIR; if ($env:ICON_FILE -and (Test-Path $env:ICON_FILE)) { $s.IconLocation = ($env:ICON_FILE + ',0') }; $s.Save(); ie4uinit.exe -show }"

:: 2. Find pythonw.exe (checks local .venv, Desktop\FPDB, Downloads\fpdb-3-development, then system PATH)
set "PYW="
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    set "PYW=%~dp0.venv\Scripts\pythonw.exe"
) else if exist "%~dp0fpdb-3-development\.venv\Scripts\pythonw.exe" (
    set "PYW=%~dp0fpdb-3-development\.venv\Scripts\pythonw.exe"
) else if exist "%USERPROFILE%\Desktop\FPDB\fpdb-3-development\.venv\Scripts\pythonw.exe" (
    set "PYW=%USERPROFILE%\Desktop\FPDB\fpdb-3-development\.venv\Scripts\pythonw.exe"
) else if exist "%USERPROFILE%\Downloads\fpdb-3-development\.venv\Scripts\pythonw.exe" (
    set "PYW=%USERPROFILE%\Downloads\fpdb-3-development\.venv\Scripts\pythonw.exe"
) else (
    for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do if not defined PYW set "PYW=%%P"
)

:: 3. Launch the Tiramisu GUI silently (with zero CMD window)
if defined PYW (
    if exist "%~dp0launcher Files\FPDB 3 Portable Tiramisu Launcher GUI.pyw" (
        start "" "%PYW%" "%~dp0launcher Files\FPDB 3 Portable Tiramisu Launcher GUI.pyw"
        exit
    )
)

:: 4. Safety Fallback if a brand-new user has no Python/venv installed yet
set "USER_EXE="
for /f "delims=" %%F in ('dir /b /s "%~dp0..\fpdb.exe" 2^>nul ^| findstr /i "fpdb-pyinstaller"') do set "USER_EXE=%%F"
if not defined USER_EXE (
    for /f "delims=" %%F in ('dir /b /s "%USERPROFILE%\Downloads\fpdb.exe" 2^>nul ^| findstr /i "fpdb-pyinstaller"') do set "USER_EXE=%%F"
)

if defined USER_EXE (
    for %%I in ("%USER_EXE%") do cd /d "%%~dpI"
    start "" "%USER_EXE%"
    exit
)

color 0E
echo ========================================================
echo   FPDB-3 Tiramisu Launcher - Setup Notice
echo ========================================================
echo.
echo   Neither a Python environment (.venv) nor a prebuilt
echo   fpdb.exe release was found on this PC yet.
echo.
echo   - For User Release: Extract fpdb-pyinstaller* in Downloads.
echo   - For Dev Build   : Set up .venv inside fpdb-3-development.
echo.
pause
exit
