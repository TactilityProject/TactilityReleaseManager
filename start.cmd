@echo off
rem Starts the release manager from cmd or Explorer by running start.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
