@echo off
setlocal
title Metal Director
cd /d "%~dp0" || goto failed
echo Metal Director
set "ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "ARCH=%PROCESSOR_ARCHITEW6432%"
if /i "%ARCH%"=="AMD64" (
    set "TARGET=x86_64-pc-windows-msvc"
    set "DIGEST=92289fa6f7d1a60d0f2d16518af4e18061a6a2f9408876ff8b74a7c7e87c212b"
) else if /i "%ARCH%"=="ARM64" (
    set "TARGET=aarch64-pc-windows-msvc"
    set "DIGEST=e36888ad39fc06a8ef6f4b1920aae0efd90a75ce189c8e4b60c7d9c90d78c0a9"
) else (
    echo A 64-bit Windows PC is required.
    goto failed
)
set "RUNTIME=local\launcher\py31318-%TARGET%"
if exist "%RUNTIME%\python\python.exe" goto launch
echo First setup - downloading a private copy of Python...
set "STAGE=local\launcher\install-%RANDOM%-%RANDOM%"
mkdir "%STAGE%" || goto failed
curl.exe -fL --progress-bar --retry 2 --connect-timeout 20 -o "%STAGE%\python.tar.gz" "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%%2B20261215-%TARGET%-install_only.tar.gz" || goto cleanup
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; if ((Get-FileHash -LiteralPath '%STAGE%\python.tar.gz' -Algorithm SHA256).Hash -ne '%DIGEST%') { Write-Error 'Python download failed verification.' }" || goto cleanup
tar.exe -xzf "%STAGE%\python.tar.gz" -C "%STAGE%" || goto cleanup
del "%STAGE%\python.tar.gz" || goto cleanup
ren "%STAGE%" "py31318-%TARGET%" || goto cleanup
:launch
"%RUNTIME%\python\python.exe" -I -u launch.py %*
if errorlevel 1 goto failed
exit /b 0
:cleanup
rmdir /s /q "%STAGE%"
:failed
echo.
echo Could not start. Check the message above, your Internet connection and folder permissions.
pause
exit /b 1
