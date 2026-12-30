@echo off
rem Starts snflwr.ai on this computer (Windows). Double-click it, or type:
rem
rem   .\START_SNFLWR.bat                             start snflwr.ai
rem   .\START_SNFLWR.bat --setup-email               turn on safety alert emails to parents
rem   .\START_SNFLWR.bat --setup-safety-contact      name an adult who is told about harm at home
rem   .\START_SNFLWR.bat --confirm-safety-contact    type the code that this adult got by email
rem
rem start_snflwr.ps1 does all of the work. This file is needed because Windows opens a
rem PowerShell script in an editor when it is double-clicked, and doesn't run one by default.
setlocal
set "SNFLWR_SETUP_COMMAND=.\START_SNFLWR.bat"

set "OPTION="
if "%~1"=="" goto :run
if /i "%~1"=="--headless" set "OPTION=-Headless"
if /i "%~1"=="/headless" set "OPTION=-Headless"
if /i "%~1"=="--setup-email" set "OPTION=-Setup setup-email"
if /i "%~1"=="--setup-safety-contact" set "OPTION=-Setup setup-safety-contact"
if /i "%~1"=="--confirm-safety-contact" set "OPTION=-Setup confirm-safety-contact"
if defined OPTION goto :run
echo Usage: START_SNFLWR.bat [--setup-email / --setup-safety-contact / --confirm-safety-contact]
exit /b 1

:run
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_snflwr.ps1" %OPTION%
if not errorlevel 1 exit /b 0
rem The window of a double-click would close before anybody can read what went wrong.
pause
exit /b 1
