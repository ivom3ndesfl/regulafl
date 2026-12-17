@echo off
setlocal
title Regula+ - Verificacao da conexao Questor Zen
pushd "%~dp0" || exit /b 1
echo O Regula+ usa o Google Chrome ja instalado neste computador.
echo Nenhum navegador adicional sera baixado.
py -3 -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.10 ou superior nao encontrado.
goto erro
:launcher
py -3 -c "import playwright" >nul 2>&1
if not errorlevel 1 goto testar_launcher
echo Instalando apenas a biblioteca Playwright...
py -3 -m pip install playwright
if errorlevel 1 goto erro
:testar_launcher
py -3 -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(channel='chrome',headless=True,timeout=30000); b.close(); p.stop()"
if errorlevel 1 goto erro
goto ok
:python
python -c "import playwright" >nul 2>&1
if not errorlevel 1 goto testar_python
echo Instalando apenas a biblioteca Playwright...
python -m pip install playwright
if errorlevel 1 goto erro
:testar_python
python -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(channel='chrome',headless=True,timeout=30000); b.close(); p.stop()"
if errorlevel 1 goto erro
:ok
echo.
echo Google Chrome verificado. Execute Iniciar.bat e sincronize os clientes.
popd
pause
exit /b 0
:erro
echo.
echo Verifique os erros acima, a instalacao do Chrome e as politicas de TI.
popd
pause
exit /b 1
