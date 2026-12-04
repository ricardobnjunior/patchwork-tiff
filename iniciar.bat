@echo off
REM Patchwork TIFF - clique duas vezes para abrir (Windows)
cd /d "%~dp0sistema"
title Patchwork TIFF
echo === Patchwork TIFF ===

REM Procura um Python 3.9+ aceitando "py", "python3" ou "python"
set "PY="
call :testar py -3
if not defined PY call :testar python3
if not defined PY call :testar python
if not defined PY (
  echo Python 3.9 ou mais novo nao encontrado - nem "py", nem "python3", nem "python".
  echo Instale em https://www.python.org/downloads/
  echo IMPORTANTE: marque a opcao "Add python.exe to PATH" na instalacao.
  start "" "https://www.python.org/downloads/"
  pause
  exit /b 1
)
echo Usando: %PY%

REM Recria o ambiente se nao existir ou estiver quebrado
".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if errorlevel 1 (
  echo Criando ambiente Python - so na primeira vez...
  if exist ".venv" rmdir /s /q ".venv"
  %PY% -m venv .venv
  if errorlevel 1 (
    echo Falha ao criar o ambiente Python.
    pause
    exit /b 1
  )
)

echo Instalando/atualizando bibliotecas...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q --disable-pip-version-check
".venv\Scripts\python.exe" -m pip install -r requirements.txt -q --disable-pip-version-check
if errorlevel 1 (
  echo Falha ao instalar as bibliotecas - verifique a internet.
  pause
  exit /b 1
)

echo Abrindo o aplicativo no navegador...
".venv\Scripts\python.exe" app.py
pause
exit /b 0

:testar
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%*"
exit /b 0
