#!/bin/bash
# Patchwork TIFF - clique duas vezes para abrir (macOS / Linux)
cd "$(dirname "$0")/sistema" || exit 1
clear
echo "=== Patchwork TIFF ==="

sair() { echo "$1"; read -r -p "Pressione Enter para sair..."; exit 1; }

# Procura um Python 3.9+ aceitando tanto "python3" quanto "python"
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && \
     "$cand" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1; then
    PY="$cand"; break
  fi
done
if [ -z "$PY" ]; then
  open "https://www.python.org/downloads/" 2>/dev/null || xdg-open "https://www.python.org/downloads/" 2>/dev/null
  sair "Python 3.9 ou mais novo nao encontrado (nem 'python3' nem 'python'). Instale em https://www.python.org/downloads/ e abra de novo."
fi
echo "Usando: $PY ($("$PY" --version 2>&1))"

# Recria o ambiente se nao existir ou estiver quebrado (ex.: Python atualizado)
if ! .venv/bin/python -c "import sys" >/dev/null 2>&1; then
  echo "Criando ambiente Python (so na primeira vez)..."
  rm -rf .venv
  "$PY" -m venv .venv || sair "Falha ao criar o ambiente Python."
fi

echo "Instalando/atualizando bibliotecas..."
.venv/bin/python -m pip install --upgrade pip -q --disable-pip-version-check
.venv/bin/python -m pip install -r requirements.txt -q --disable-pip-version-check || \
  sair "Falha ao instalar as bibliotecas (verifique a internet)."

echo "Abrindo o aplicativo no navegador..."
.venv/bin/python app.py
