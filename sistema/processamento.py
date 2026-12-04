"""Núcleo do processamento: prepara cada arte no tamanho em cm e monta a folha final.

Cuidados de qualidade:
- reamostragem Lanczos (a de melhor qualidade do Pillow), com alfa pré-multiplicado (sem halos);
- com rotação, a arte é ampliada primeiro e girada já no tamanho final (bordas mais limpas);
- cores convertidas para sRGB e perfil ICC sRGB embutido em todos os TIFFs;
- saída sem perdas (TIFF Deflate/LZW com preditor ou PNG) e DPI gravado, para a gráfica ler o tamanho em cm.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps
from scipy import ndimage, signal

Image.MAX_IMAGE_PIXELS = None  # permite montagens grandes (ex.: 600 dpi)

CM_POR_POLEGADA = 2.54
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
SRGB_ICC = SRGB.tobytes()
MODOS = ("ajustar", "esticar", "cortar")


def cm_px(cm: float, dpi: int) -> int:
    return max(1, round(float(cm) / CM_POR_POLEGADA * dpi))


def px_cm(px: int, dpi: int) -> float:
    return px / dpi * CM_POR_POLEGADA


def abrir(caminho) -> Image.Image:
    """Abre a imagem, corrige a orientação da câmera e converte as cores para sRGB."""
    img = Image.open(caminho)
    img.load()
    img = ImageOps.exif_transpose(img)
    icc = img.info.get("icc_profile")

    tem_alfa = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
    if img.mode not in ("RGB", "RGBA", "CMYK"):
        img = img.convert("RGBA" if tem_alfa else "RGB")

    if icc:
        try:
            origem = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            modo_saida = "RGBA" if img.mode == "RGBA" else "RGB"
            img = ImageCms.profileToProfile(img, origem, SRGB, outputMode=modo_saida)
        except Exception:
            pass  # perfil inválido: segue com a conversão simples
    if img.mode == "CMYK":
        img = img.convert("RGB")
    return img


def remover_fundo(img: Image.Image, tolerancia: int = 40) -> Image.Image:
    """Torna transparente o fundo de cor uniforme que encosta nas bordas.
    Áreas da mesma cor DENTRO da arte (não ligadas à borda) são preservadas."""
    a = np.asarray(img.convert("RGB"), dtype=np.int16)
    borda = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    cor_fundo = np.median(borda, axis=0)
    candidato = np.abs(a - cor_fundo).max(axis=2) <= tolerancia

    rotulos, _ = ndimage.label(candidato)
    ids_borda = np.unique(np.concatenate([rotulos[0], rotulos[-1], rotulos[:, 0], rotulos[:, -1]]))
    ids_borda = ids_borda[ids_borda != 0]
    fundo = np.isin(rotulos, ids_borda)

    alfa = np.where(fundo, 0, 255).astype(np.uint8)
    if img.mode == "RGBA":
        alfa = np.minimum(alfa, np.asarray(img.getchannel("A")))
    rgba = img.convert("RGBA")
    rgba.putalpha(Image.fromarray(alfa, "L"))
    return rgba


def tem_transparencia(img: Image.Image) -> bool:
    return img.mode == "RGBA" and img.getchannel("A").getextrema()[0] < 255


def recortar(img: Image.Image, remover: bool, tolerancia: int = 40) -> Image.Image:
    """Devolve a arte em RGBA, sem o fundo vazio em volta (sem girar)."""
    if tem_transparencia(img):
        rgba = img.convert("RGBA")  # já tem fundo transparente: mantém
    elif remover:
        rgba = remover_fundo(img, tolerancia)
    else:
        rgba = img.convert("RGBA")
    bbox = rgba.getchannel("A").getbbox()
    if not bbox:
        raise ValueError("a imagem ficou vazia após remover o fundo (tente desligar 'remover fundo')")
    return rgba.crop(bbox)


def girar(rgba: Image.Image, graus: float) -> Image.Image:
    if not graus:
        return rgba
    r = rgba.rotate(graus, expand=True, resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0))
    bbox = r.getchannel("A").getbbox()
    return r.crop(bbox) if bbox else r


def gerar_peca(arte: Image.Image, graus: float, largura_cm: float, altura_cm: float,
               modo: str, dpi: int) -> tuple[Image.Image, float]:
    """Gera a peça com exatamente largura_cm x altura_cm no dpi pedido.
    Retorna (imagem, fator de ampliação aplicado sobre a arte original)."""
    if modo not in MODOS:
        raise ValueError(f"modo inválido: {modo}")
    alvo = (cm_px(largura_cm, dpi), cm_px(altura_cm, dpi))

    ref = girar(arte, graus)  # só para saber a proporção final após o giro
    sx, sy = alvo[0] / ref.width, alvo[1] / ref.height
    escala = min(sx, sy) if modo == "ajustar" else max(sx, sy)

    if graus:
        grande = arte.resize((max(1, round(arte.width * escala)), max(1, round(arte.height * escala))),
                             Image.LANCZOS)
        grande = girar(grande, graus)
    else:
        grande = arte.resize((max(1, round(arte.width * escala)), max(1, round(arte.height * escala))),
                             Image.LANCZOS)

    if modo == "esticar":
        peca = grande.resize(alvo, Image.LANCZOS)
    elif modo == "cortar":
        peca = ImageOps.fit(grande, alvo, Image.LANCZOS)
    else:
        dims = (min(alvo[0], max(1, round(ref.width * escala))), min(alvo[1], max(1, round(ref.height * escala))))
        if grande.size != dims:
            grande = grande.resize(dims, Image.LANCZOS)
        peca = Image.new("RGBA", alvo, (0, 0, 0, 0))
        peca.alpha_composite(grande, ((alvo[0] - dims[0]) // 2, (alvo[1] - dims[1]) // 2))
    return peca, escala


def aparar(peca: Image.Image) -> Image.Image:
    """Remove a sobra transparente em volta da arte (para não desperdiçar tecido)."""
    bbox = peca.getchannel("A").getbbox()
    return peca.crop(bbox) if bbox else peca


# ---------------------------------------------------------------------------
# Encaixe automático (nesting) das peças na folha
#
# Cada peça vira uma máscara numa grade de CELULA_CM. As peças são colocadas da
# maior para a menor, sempre na posição livre mais "alta e à esquerda" possível
# (bottom-left fill), testando giros de 0/90/180/270° se permitido. A checagem de
# sobreposição em todas as posições é feita de uma vez via convolução (FFT).
# A máscara é conservadora (qualquer pixel visível ocupa a célula inteira) e o
# espaço entre peças é garantido pela dilatação das peças já colocadas.
# ---------------------------------------------------------------------------
CELULA_CM = 0.5
PX_POR_CM_LAYOUT = 10                       # resolução das miniaturas usadas no encaixe
SUB = int(round(CELULA_CM * PX_POR_CM_LAYOUT))  # px de miniatura por célula
DPI_LAYOUT = PX_POR_CM_LAYOUT * CM_POR_POLEGADA
GIROS = {1: Image.ROTATE_90, 2: Image.ROTATE_180, 3: Image.ROTATE_270}  # anti-horário, igual ao np.rot90


def reduzir(arte: Image.Image, max_lado: int = 1200) -> Image.Image:
    peq = arte.copy()
    peq.thumbnail((max_lado, max_lado), Image.LANCZOS)
    return peq


def completar(img: Image.Image, w: int, h: int) -> Image.Image:
    """Aumenta a tela (transparente à direita/embaixo) para w x h."""
    if img.size == (w, h):
        return img
    tela = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    tela.paste(img.crop((0, 0, min(w, img.width), min(h, img.height))), (0, 0))
    return tela


def peca_layout(arte_peq: Image.Image, cfg: dict, contorno: bool):
    """Gera a peça em baixa resolução (para prévia) e a máscara em células."""
    peca, _ = gerar_peca(arte_peq, float(cfg.get("girar") or 0), float(cfg["largura_cm"]),
                         float(cfg["altura_cm"]), cfg.get("modo", "ajustar"), DPI_LAYOUT)
    wc, hc = -(-peca.width // SUB), -(-peca.height // SUB)
    peca = completar(peca, wc * SUB, hc * SUB)
    a = np.asarray(peca.getchannel("A")) > 0
    mascara = a.reshape(hc, SUB, wc, SUB).any(axis=(1, 3))
    if not contorno and mascara.any():  # modo retângulo: ocupa o retângulo da arte inteiro
        ys, xs = np.nonzero(mascara)
        mascara[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
    return peca, mascara


def _aparar_mascara(m: np.ndarray):
    ys, xs = np.nonzero(m)
    y0, x0 = ys.min(), xs.min()
    return m[y0:ys.max() + 1, x0:xs.max() + 1], int(y0), int(x0)


def _estrutura_espaco(s: int) -> np.ndarray:
    """Células bloqueadas em volta de uma célula ocupada para garantir s células de distância real."""
    r = s + 1
    d = np.arange(-r, r + 1)
    dy, dx = np.meshgrid(d, d, indexing="ij")
    gy, gx = np.maximum(np.abs(dy) - 1, 0), np.maximum(np.abs(dx) - 1, 0)
    est = (gy ** 2 + gx ** 2) < s ** 2
    est[r, r] = True
    return est


def _or_em(grade: np.ndarray, bloco: np.ndarray, y: int, x: int) -> None:
    H, W = grade.shape
    h, w = bloco.shape
    y0, x0, y1, x1 = max(0, y), max(0, x), min(H, y + h), min(W, x + w)
    if y1 > y0 and x1 > x0:
        grade[y0:y1, x0:x1] |= bloco[y0 - y:y1 - y, x0 - x:x1 - x]


def _empacotar_largura(variantes, ordem, W: int, s: int, est: np.ndarray, giros, fixos: dict):
    r = s + 1
    extra = max((y + variantes[i][k][0].shape[0] for i, (k, y, x) in fixos.items()), default=0)
    altura_max = sum(max(v[0][0].shape) for v in variantes) + (s + 1) * len(variantes) + 1 + extra
    ocupado = np.zeros((altura_max, W), dtype=bool)  # já inclui a margem de espaço

    def marcar(m, y, x):
        if s > 0:
            _or_em(ocupado, ndimage.binary_dilation(np.pad(m, r), structure=est), y - r, x - r)
        else:
            _or_em(ocupado, m, y, x)

    colocadas = [None] * len(variantes)
    for i, (k, y, x) in fixos.items():  # posições definidas pelo usuário
        marcar(variantes[i][k][0], y, x)
        colocadas[i] = (k, y, x)
    for i in ordem:
        if i in fixos:
            continue
        melhor = None
        for k in giros:
            m = variantes[i][k][0]
            h, w = m.shape
            if w > W:
                continue
            sobrepos = signal.fftconvolve(ocupado.astype(np.float32), m[::-1, ::-1].astype(np.float32), mode="valid")
            livres = np.argwhere(sobrepos < 0.5)
            if not len(livres):
                continue
            nota = (livres[:, 0] + h) * (W + 1) + livres[:, 1]  # menor "fundo", depois mais à esquerda
            j = int(np.argmin(nota))
            cand = (int(nota[j]), k, int(livres[j, 0]), int(livres[j, 1]))
            if melhor is None or cand < melhor:
                melhor = cand
        if melhor is None:
            return None
        _, k, y, x = melhor
        marcar(variantes[i][k][0], y, x)
        colocadas[i] = (k, y, x)
    larg = max(x + variantes[i][k][0].shape[1] for i, (k, y, x) in enumerate(colocadas))
    alt = max(y + variantes[i][k][0].shape[0] for i, (k, y, x) in enumerate(colocadas))
    return colocadas, larg, alt


def _sobreposicoes(variantes, colocadas, s: int, est: np.ndarray) -> list:
    """Pares de peças que se tocam/sobrepõem respeitando o espaço mínimo."""
    r = s + 1
    pares = []
    for i, (ki, yi, xi) in enumerate(colocadas):
        mi = variantes[i][ki][0]
        di = ndimage.binary_dilation(np.pad(mi, r), structure=est) if s > 0 else np.pad(mi, r)
        y0i, x0i = yi - r, xi - r
        for j in range(i + 1, len(colocadas)):
            kj, yj, xj = colocadas[j]
            mj = variantes[j][kj][0]
            ya, yb = max(y0i, yj), min(y0i + di.shape[0], yj + mj.shape[0])
            xa, xb = max(x0i, xj), min(x0i + di.shape[1], xj + mj.shape[1])
            if ya < yb and xa < xb and (di[ya - y0i:yb - y0i, xa - x0i:xb - x0i] & mj[ya - yj:yb - yj, xa - xj:xb - xj]).any():
                pares.append([i, j])
    return pares


def empacotar(mascaras: list, espaco_cm: float, largura_folha_cm: float | None, permitir_giro: bool,
              fixos: dict | None = None) -> dict:
    """Escolhe giro e posição (em células) de cada peça. `fixos` = {índice: (giro, y, x)} definidos à mão."""
    fixos = fixos or {}
    s = int(np.ceil((espaco_cm or 0) / CELULA_CM - 1e-9))
    est = _estrutura_espaco(s)
    giros = (0, 1, 2, 3) if permitir_giro else (0,)
    variantes = [[_aparar_mascara(np.rot90(m, k)) for k in range(4)] for m in mascaras]
    # várias ordens de encaixe; fica a que gastar menos área
    idx = range(len(mascaras))
    ordens = {tuple(sorted(idx, key=chave)) for chave in (
        lambda i: -int(mascaras[i].sum()),                       # maior área primeiro
        lambda i: -max(variantes[i][0][0].shape),                # maior dimensão primeiro
        lambda i: -variantes[i][0][0].shape[0],                  # mais alta primeiro
        lambda i: -variantes[i][0][0].shape[1],                  # mais larga primeiro
        lambda i: -(variantes[i][0][0].shape[0] * variantes[i][0][0].shape[1]),  # maior retângulo
    )}
    livres = [i for i in range(len(mascaras)) if i not in fixos]

    def menor_largura(i):
        return min(variantes[i][k][0].shape[1] for k in giros)

    ext_fixos = max((x + variantes[i][k][0].shape[1] for i, (k, y, x) in fixos.items()), default=0)
    if largura_folha_cm:
        W = int(np.floor(largura_folha_cm / CELULA_CM + 1e-9))
        for i in livres:
            if menor_largura(i) > W:
                raise ValueError(f"PECA:{i}")
        candidatos = [_empacotar_largura(variantes, o, W, s, est, giros, fixos) for o in ordens]
    else:
        wmin = max([menor_largura(i) for i in livres] + [ext_fixos, 1])
        wsoma = max(wmin, ext_fixos + sum(variantes[i][0][0].shape[1] + s for i in livres))
        larguras = sorted({int(round(v)) for v in np.linspace(wmin, wsoma, 14)}) if livres else [wmin]
        if not livres:
            ordens = {tuple(idx)}
        candidatos = [_empacotar_largura(variantes, o, W, s, est, giros, fixos) for W in larguras for o in ordens]
    candidatos = [c for c in candidatos if c]
    if not candidatos:
        raise ValueError("não foi possível encaixar as peças nessa largura de folha")
    colocadas, larg, alt = min(candidatos, key=lambda c: (c[1] * c[2], max(c[1], c[2])))
    itens = []
    for i, (k, y, x) in enumerate(colocadas):
        m, oy, ox = variantes[i][k]
        itens.append({"giro": k, "y": y, "x": x, "oy": oy, "ox": ox, "h": m.shape[0], "w": m.shape[1]})
    W_folha = int(np.floor(largura_folha_cm / CELULA_CM + 1e-9)) if largura_folha_cm else None
    return {"itens": itens, "largura_cel": larg, "altura_cel": alt,
            "sobreposicoes": _sobreposicoes(variantes, colocadas, s, est),
            "fora_da_folha": [i for i, it in enumerate(itens) if W_folha and it["x"] + it["w"] > W_folha]}


def compor(pecas: list, layout: dict, px_por_celula: float) -> Image.Image:
    """Monta a folha a partir das peças (telas completas) e do layout em células."""
    W = int(np.ceil(layout["largura_cel"] * px_por_celula)) + 2
    H = int(np.ceil(layout["altura_cel"] * px_por_celula)) + 2
    folha = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for peca, it in zip(pecas, layout["itens"]):
        c = peca.transpose(GIROS[it["giro"]]) if it["giro"] else peca
        esq, topo = int(round(it["ox"] * px_por_celula)), int(round(it["oy"] * px_por_celula))
        dx, dy = int(round(it["x"] * px_por_celula)), int(round(it["y"] * px_por_celula))
        c = c.crop((esq, topo, min(c.width, esq + W - dx), min(c.height, topo + H - dy)))
        folha.alpha_composite(c, (dx, dy))
    return aparar(folha)


def _fixos(cfgs: list[dict]) -> dict:
    fixos = {}
    for i, c in enumerate(cfgs):
        pos = c.get("pos")
        if pos:
            fixos[i] = (int(pos.get("giro", 0)) % 4, max(0, int(pos["y"])), max(0, int(pos["x"])))
    return fixos


def montar_layout(itens: list[dict], espaco_cm: float, largura_folha_cm: float | None,
                  contorno: bool, permitir_giro: bool):
    """itens: [{arte_peq, cfg}] -> (pecas de prévia, layout). Respeita cfg["pos"] quando definido."""
    previas, mascaras = [], []
    for it in itens:
        peca, m = peca_layout(it["arte_peq"], it["cfg"], contorno)
        previas.append(peca)
        mascaras.append(m)
    try:
        layout = empacotar(mascaras, espaco_cm, largura_folha_cm, permitir_giro, _fixos([it["cfg"] for it in itens]))
    except ValueError as e:
        if str(e).startswith("PECA:"):
            nome = itens[int(str(e)[5:])]["cfg"].get("nome", "peça")
            raise ValueError(f"a peça '{nome}' não cabe na folha de {largura_folha_cm} cm, nem girada") from None
        raise
    return previas, layout


def _png64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False, compress_level=3)
    import base64
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def gerar_previa(itens: list[dict], espaco_cm: float, largura_folha_cm: float | None,
                 contorno: bool, permitir_giro: bool) -> dict:
    """Layout para o editor da página: posição (em células) e imagem de cada peça."""
    previas, layout = montar_layout(itens, espaco_cm, largura_folha_cm, contorno, permitir_giro)
    folha = compor(previas, layout, SUB)
    larg_cm, alt_cm = folha.width / PX_POR_CM_LAYOUT, folha.height / PX_POR_CM_LAYOUT
    usado = sum(float(np.count_nonzero(np.asarray(p.getchannel("A")) > 0)) for p in previas) / PX_POR_CM_LAYOUT ** 2
    pecas = []
    for peca, it in zip(previas, layout["itens"]):
        c = peca.transpose(GIROS[it["giro"]]) if it["giro"] else peca
        sprite = c.crop((it["ox"] * SUB, it["oy"] * SUB, (it["ox"] + it["w"]) * SUB, (it["oy"] + it["h"]) * SUB))
        pecas.append({"x": it["x"], "y": it["y"], "w": it["w"], "h": it["h"], "giro": it["giro"], "imagem": _png64(sprite)})
    return {"largura_cm": round(larg_cm, 1), "altura_cm": round(alt_cm, 1),
            "aproveitamento": round(100 * usado / max(larg_cm * alt_cm, 1e-9)),
            "celula_cm": CELULA_CM, "pecas": pecas,
            "sobreposicoes": layout["sobreposicoes"], "fora_da_folha": layout["fora_da_folha"]}


FORMATOS = {
    # todos sem perda: a imagem salva é idêntica pixel a pixel
    "tiff": ("tif", "TIFF Deflate + preditor (padrão, ~45% menor que LZW)"),
    "tiff_lzw": ("tif", "TIFF LZW + preditor (compatibilidade máxima)"),
    "png": ("png", "PNG (o menor arquivo)"),
}
PREDITOR_HORIZONTAL = {317: 2}  # tag TIFF Predictor=2: comprime muito melhor imagens contínuas


def extensao(formato: str) -> str:
    return FORMATOS.get(formato, FORMATOS["tiff"])[0]


def salvar(img: Image.Image, destino, dpi: int, formato: str = "tiff") -> None:
    """Salva sem perda, com DPI gravado (tamanho em cm) e perfil sRGB."""
    if formato == "png":
        img.save(destino, format="PNG", dpi=(dpi, dpi), icc_profile=SRGB_ICC, compress_level=6)
    else:
        comp = "tiff_lzw" if formato == "tiff_lzw" else "tiff_adobe_deflate"
        img.save(destino, format="TIFF", dpi=(dpi, dpi), compression=comp, icc_profile=SRGB_ICC,
                 tiffinfo=PREDITOR_HORIZONTAL)


def salvar_tiff(img: Image.Image, destino, dpi: int) -> None:
    salvar(img, destino, dpi, "tiff")


def nome_seguro(nome: str, usados: set) -> str:
    base = re.sub(r"[^\w\-]+", "_", Path(nome).stem, flags=re.UNICODE).strip("_") or "peca"
    nome, n = base, 2
    while nome.lower() in usados:
        nome, n = f"{base}_{n}", n + 1
    usados.add(nome.lower())
    return nome


def processar(pecas: list[dict], dpi: int, espaco_cm: float, largura_folha_cm: float | None,
              pasta_saida: Path, contorno: bool = True, permitir_giro: bool = True,
              formato: str = "tiff") -> dict:
    """pecas: [{caminho, nome, largura_cm, altura_cm, modo, girar, remover_fundo}]"""
    pasta_saida.mkdir(parents=True, exist_ok=True)

    usados, geradas, itens, relatorio = set(), [], [], []
    for p in pecas:
        arte = recortar(abrir(p["caminho"]), bool(p.get("remover_fundo", True)))
        peca, escala = gerar_peca(arte, float(p.get("girar") or 0), float(p["largura_cm"]),
                                  float(p["altura_cm"]), p.get("modo", "ajustar"), dpi)
        nome = nome_seguro(p["nome"], usados)
        salvar(peca, pasta_saida / f"{nome}.{extensao(formato)}", dpi, formato)
        geradas.append(peca)
        itens.append({"arte_peq": reduzir(arte), "cfg": p})
        na_folha = aparar(peca)
        relatorio.append({"nome": nome, "largura_cm": round(px_cm(peca.width, dpi), 2),
                          "altura_cm": round(px_cm(peca.height, dpi), 2),
                          "na_montagem_cm": [round(px_cm(na_folha.width, dpi), 2), round(px_cm(na_folha.height, dpi), 2)],
                          "pixels": f"{peca.width}x{peca.height}", "ampliacao": round(escala, 2),
                          "dpi_efetivo": round(dpi / escala) if escala else dpi})

    # o encaixe é calculado nas miniaturas (igual à prévia) e aplicado às peças em alta resolução
    _, layout = montar_layout(itens, espaco_cm, largura_folha_cm, contorno, permitir_giro)
    px_cel = CELULA_CM / CM_POR_POLEGADA * dpi
    telas = []
    for peca, it in zip(geradas, itens):
        m = peca_layout(it["arte_peq"], it["cfg"], contorno)[1]
        telas.append(completar(peca, int(round(m.shape[1] * px_cel)), int(round(m.shape[0] * px_cel))))
    montagem = compor(telas, layout, px_cel)
    del telas
    salvar(montagem, pasta_saida / f"montagem.{extensao(formato)}", dpi, formato)
    for r, it in zip(relatorio, layout["itens"]):
        r["giro_no_encaixe"] = it["giro"] * 90

    previa = Image.new("RGBA", montagem.size, (255, 255, 255, 255))
    previa.alpha_composite(montagem)
    previa.thumbnail((2400, 2400), Image.LANCZOS)
    previa.convert("RGB").save(pasta_saida / "montagem_previa.png")

    larg, alt = montagem.size
    area = px_cm(larg, dpi) * px_cm(alt, dpi)
    usado = sum(float(np.count_nonzero(np.asarray(g.getchannel("A")) > 0)) for g in geradas) * (CM_POR_POLEGADA / dpi) ** 2
    return {"formato": formato, "extensao": extensao(formato),
            "montagem": {"largura_cm": round(px_cm(larg, dpi), 2), "altura_cm": round(px_cm(alt, dpi), 2),
                         "pixels": f"{larg}x{alt}", "dpi": dpi, "aproveitamento": round(100 * usado / max(area, 1e-9))},
            "pecas": relatorio}
