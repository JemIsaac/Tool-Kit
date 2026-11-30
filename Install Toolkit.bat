@echo off
title Installing Toolkit
rem Double-click to build and install (or update) Toolkit. No admin rights needed.
set "TK_SETUP=%~dp0app\setup"
set "TK_ERR=%~dp0app\setup\install-errors.txt"
echo.
echo   Starting the Toolkit installer...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($env:TK_SETUP + '\install.ps1')))" 2> "%TK_ERR%"
if errorlevel 2 goto done
if not errorlevel 1 goto done
echo.
echo   First method didn't work - trying another way...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%TK_SETUP%\install.ps1" 2>> "%TK_ERR%"
if errorlevel 2 goto done
if not errorlevel 1 goto done
echo.
echo   ------------------------------------------------------------
echo   The installer could not finish. Details:
echo.
type "%TK_ERR%"
echo   ------------------------------------------------------------
echo   (These details are saved in app\setup\install-errors.txt)
echo.
pause
exit /b 1
:done
del "%TK_ERR%" >nul 2>nul
exit /b 0
