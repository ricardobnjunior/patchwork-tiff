"""Patchwork TIFF: interface web local para gerar as artes em TIFF no tamanho em cm."""
from __future__ import annotations

import atexit
import base64
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import traceback
import uuid
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

import processamento as proc

PORTA = int(os.environ.get("PORTA", "8765"))
URL = f"http://127.0.0.1:{PORTA}"
BASE = Path(__file__).resolve().parent
SAIDAS = BASE / "saidas"
UPLOADS = Path(tempfile.mkdtemp(prefix="patchwork_"))
atexit.register(shutil.rmtree, UPLOADS, True)

app = Flask(__name__)
arquivos: dict[str, dict] = {}  # id -> {"caminho": Path, "nome": str}
_cache_peq: dict[tuple, object] = {}  # (id, remover_fundo) -> arte reduzida (para prévia do encaixe)
_trava_cache = threading.Lock()


def arte_reduzida(id_: str, remover: bool):
    chave = (id_, remover)
    with _trava_cache:
        if chave in _cache_peq:
            return _cache_peq[chave]
    arte = proc.reduzir(proc.recortar(proc.abrir(arquivos[id_]["caminho"]), remover))
    with _trava_cache:
        _cache_peq[chave] = arte
    return arte


def opcoes(d: dict):
    dpi = int(d.get("dpi", 300))
    espaco = float(d.get("espaco_cm") or 0)
    folha = float(d["largura_folha_cm"]) if d.get("largura_folha_cm") else None
    contorno = bool(d.get("encaixe_contorno", True))
    giro = bool(d.get("girar_no_encaixe", True))
    pecas = []
    for p in d.get("pecas", []):
        if p.get("id") not in arquivos:
            raise LookupError("uma das imagens não está mais no servidor; envie novamente")
        if not (float(p.get("largura_cm") or 0) > 0 and float(p.get("altura_cm") or 0) > 0):
            raise ValueError(f"informe largura e altura em cm para '{p.get('nome')}'")
        pecas.append({**p, "caminho": arquivos[p["id"]]["caminho"]})
    if not pecas:
        raise ValueError("envie ao menos uma imagem")
    return dpi, espaco, folha, contorno, giro, pecas


def analisar(id_: str, graus: float, remover: bool) -> dict:
    info = arquivos[id_]
    img = proc.abrir(info["caminho"])
    original = img.size
    arte = proc.girar(proc.recortar(img, remover), graus)
    miniatura = arte.copy()
    miniatura.thumbnail((520, 520), proc.Image.LANCZOS)
    buf = io.BytesIO()
    miniatura.save(buf, format="PNG")
    return {"id": id_, "nome": info["nome"],
            "original_px": list(original),
            "largura_px": arte.width, "altura_px": arte.height,
            "miniatura": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}


def erro(msg: str, status: int = 400):
    return jsonify({"erro": msg}), status


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/upload")
def upload():
    f = request.files.get("arquivo")
    if not f or not f.filename:
        return erro("nenhum arquivo enviado")
    id_ = uuid.uuid4().hex
    caminho = UPLOADS / (id_ + Path(f.filename).suffix.lower())
    f.save(caminho)
    arquivos[id_] = {"caminho": caminho, "nome": Path(f.filename).stem}
    try:
        return jsonify(analisar(id_, 0, True))
    except Exception as e:
        arquivos.pop(id_, None)
        caminho.unlink(missing_ok=True)
        return erro(f"não foi possível abrir '{f.filename}': {e}")


@app.post("/api/analisar")
def reanalisar():
    d = request.get_json(force=True)
    if d.get("id") not in arquivos:
        return erro("imagem não encontrada; envie novamente", 404)
    try:
        return jsonify(analisar(d["id"], float(d.get("girar") or 0), bool(d.get("remover_fundo", True))))
    except Exception as e:
        return erro(str(e))


@app.post("/api/previa")
def previa():
    d = request.get_json(force=True)
    try:
        _, espaco, folha, contorno, giro, pecas = opcoes(d)
        itens = [{"arte_peq": arte_reduzida(p["id"], bool(p.get("remover_fundo", True))), "cfg": p} for p in pecas]
        img, info = proc.gerar_previa(itens, espaco, folha, contorno, giro)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        info["imagem"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        return jsonify(info)
    except LookupError as e:
        return erro(str(e), 404)
    except ValueError as e:
        return erro(str(e))
    except Exception as e:
        traceback.print_exc()
        return erro(f"erro inesperado: {e}", 500)


@app.post("/api/processar")
def processar():
    d = request.get_json(force=True)
    try:
        dpi, espaco, folha, contorno, giro, pecas = opcoes(d)

        carimbo = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        pasta = SAIDAS / f"patchwork_{carimbo}"
        relatorio = proc.processar(pecas, dpi, espaco, folha, pasta, contorno, giro)
        (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")

        zip_path = SAIDAS / f"patchwork_{carimbo}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:  # TIFF já está comprimido (LZW)
            for arq in sorted(pasta.iterdir()):
                z.write(arq, arq.name)

        resp = send_file(zip_path, as_attachment=True, download_name=zip_path.name, mimetype="application/zip")
        resp.headers["X-Pasta"] = str(pasta)
        resp.headers["X-Relatorio"] = base64.b64encode(json.dumps(relatorio).encode()).decode()
        resp.headers["Access-Control-Expose-Headers"] = "X-Pasta, X-Relatorio"
        return resp
    except LookupError as e:
        return erro(str(e), 404)
    except ValueError as e:
        return erro(str(e))
    except Exception as e:
        traceback.print_exc()
        return erro(f"erro inesperado: {e}", 500)


def porta_ocupada() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORTA)) == 0


if __name__ == "__main__":
    if porta_ocupada():
        print(f"O aplicativo já está aberto em {URL}. Abrindo o navegador...")
        webbrowser.open(URL)
        sys.exit(0)
    SAIDAS.mkdir(exist_ok=True)
    print("=" * 60)
    print(f"  Patchwork TIFF rodando em {URL}")
    print(f"  Arquivos gerados ficam em: {SAIDAS}")
    print("  Para encerrar, feche esta janela (ou Ctrl+C).")
    print("=" * 60)
    threading.Timer(1.2, lambda: webbrowser.open(URL)).start()
    app.run(host="127.0.0.1", port=PORTA, threaded=True, debug=False)
