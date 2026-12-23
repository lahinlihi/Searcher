@echo off
rem HIGH-SEARCH server watchdog - registers a Windows scheduled task that runs every 5 minutes.
rem If the server process is gone it starts start_server.vbs again and sends an alert mail.
rem Run this file once (double-click). To remove:  schtasks /Delete /TN "HighSearch Watchdog" /F
rem (ASCII only on purpose: cmd reads .bat files in the ANSI code page.)

set "ROOT=%~dp0"
set "PYW=C:\Python314\pythonw.exe"
if not exist "%PYW%" (
    echo pythonw.exe not found at %PYW% - edit PYW in this file.
    pause
    exit /b 1
)

schtasks /Create /TN "HighSearch Watchdog" /SC MINUTE /MO 5 /TR "\"%PYW%\" \"%ROOT%tools\watchdog.py\"" /F
if errorlevel 1 (
    echo Failed to register the task.
    pause
    exit /b 1
)
echo.
echo Registered. The watchdog runs every 5 minutes while you are signed in.
echo Log: %ROOT%logs\watchdog.log
schtasks /Query /TN "HighSearch Watchdog" /FO LIST | findstr /C:"TaskName" /C:"Next Run Time" /C:"Status"
pause
