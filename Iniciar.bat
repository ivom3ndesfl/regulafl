@echo off
setlocal
title Regula+ 2.3.4
pushd "%~dp0" || exit /b 1
echo Regula+ 2.3.4 - Mantenha esta janela aberta.
py -3 -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.10 ou superior nao encontrado. Instale o Python e tente novamente.
goto fim
:launcher
py -3 -u servidor.py
goto fim
:python
python -u servidor.py
:fim
popd
pause
