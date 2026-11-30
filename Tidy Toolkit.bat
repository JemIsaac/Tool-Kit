@echo off
title Tidying Toolkit
rem Double-click to remove files that older versions of Toolkit used and this one doesn't.
rem It only touches this Toolkit folder and Toolkit's own build files, and asks before deleting anything.
cd /d "%~dp0"
echo.
echo   ==============================================
echo     Toolkit  -  tidy up
echo   ==============================================
echo.
echo   This removes files Toolkit no longer uses:
echo     - the old shared-folder update settings and publish script
echo     - old screenshots and an old built-in backdrop
echo     - Python cache folders and old install logs
echo     - old installers left in Toolkit's build folder
echo.
choice /c YN /m "  Go ahead"
if errorlevel 2 goto stopped

call :remove "app\team.config"
call :remove "app\setup\publish.py"
call :remove "app\assets\update_source.txt"
call :remove "app\assets\build_number.txt"
for %%f in ("app\assets\screenshot_*.png" "app\assets\backgrounds\01 *.jpg" "app\setup\install-log*.txt" "app\setup\install-errors.txt") do call :remove "%%~f"
for /d /r "app" %%d in (__pycache__) do if exist "%%d" (
    rd /s /q "%%d"
    echo     Removed %%d
)
for %%f in ("%LOCALAPPDATA%\Toolkit\build\releases\Toolkit-Setup-*.exe" "%LOCALAPPDATA%\Toolkit\build\releases\latest.json") do call :remove "%%~f"

if exist "Toolkit Updates\" (
    echo.
    echo   The "Toolkit Updates" folder is how copies of Toolkit older than 2.5.0 get updates.
    echo   Toolkit 2.5.0 and newer update from GitHub instead. Deleting it here also removes it
    echo   for anyone it's shared with, so only do this once everyone has 2.5.0 or newer.
    echo.
    choice /c YN /m "  Delete the Toolkit Updates folder"
    if not errorlevel 2 (
        rd /s /q "Toolkit Updates"
        echo     Removed Toolkit Updates
    )
)

echo.
echo   All tidy.
echo.
pause
exit /b 0

:stopped
echo.
echo   Nothing was changed.
echo.
pause
exit /b 0

:remove
for %%g in ("%~1") do if exist "%%~g" (
    del /f /q "%%~g"
    echo     Removed %%~nxg
)
exit /b 0
