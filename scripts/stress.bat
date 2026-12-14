@echo off
rem Prueba de estres de los RNF (change 14-stress-test-rnf). Usa scripts/stress.sh, asi que hace falta bash (Git for Windows) y Docker.
rem Uso: scripts\stress.bat [--full] [--print-config] [--help] [escenario ...]
cd /d "%~dp0.."

where bash >nul 2>&1
if errorlevel 1 goto sin_bash

bash scripts/stress.sh %*
exit /b %errorlevel%

:sin_bash
echo No se encontro bash. Instala Git for Windows y vuelve a ejecutar scripts\stress.bat.
exit /b 1
