"""Núcleo do processamento: prepara cada arte no tamanho em cm e monta a folha final.

Cuidados de qualidade:
- reamostragem Lanczos (a de melhor qualidade do Pillow), com alfa pré-multiplicado (sem halos);
- com rotação, a arte é ampliada primeiro e girada já no tamanho final (bordas mais limpas);
- cores convertidas para sRGB e perfil ICC sRGB embutido em todos os TIFFs;
- TIFF com compressão LZW (sem perdas) e DPI gravado, para a gráfica ler o tamanho em cm.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageOps
from scipy import ndimage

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


def posicionar(tamanhos: list[tuple[int, int]], espaco: int, largura_max: int | None):
    """Coloca as peças em linhas, da esquerda para a direita, quebrando quando passa da largura.
    O espaço fica só ENTRE as peças; a folha não tem margem externa."""
    posicoes, x, y, altura_linha, largura_total = [], 0, 0, 0, 0
    for w, h in tamanhos:
        if largura_max and x > 0 and x + w > largura_max:
            x, y, altura_linha = 0, y + altura_linha + espaco, 0
        posicoes.append((x, y))
        largura_total = max(largura_total, x + w)
        x += w + espaco
        altura_linha = max(altura_linha, h)
    return posicoes, largura_total, y + altura_linha


def salvar_tiff(img: Image.Image, destino, dpi: int) -> None:
    img.save(destino, format="TIFF", dpi=(dpi, dpi), compression="tiff_lzw", icc_profile=SRGB_ICC)


def nome_seguro(nome: str, usados: set) -> str:
    base = re.sub(r"[^\w\-]+", "_", Path(nome).stem, flags=re.UNICODE).strip("_") or "peca"
    nome, n = base, 2
    while nome.lower() in usados:
        nome, n = f"{base}_{n}", n + 1
    usados.add(nome.lower())
    return nome


def processar(pecas: list[dict], dpi: int, espaco_cm: float, largura_folha_cm: float | None,
              pasta_saida: Path) -> dict:
    """pecas: [{caminho, nome, largura_cm, altura_cm, modo, girar, remover_fundo}]"""
    pasta_saida.mkdir(parents=True, exist_ok=True)
    espaco = cm_px(espaco_cm, dpi) if espaco_cm else 0
    largura_max = cm_px(largura_folha_cm, dpi) if largura_folha_cm else None

    usados, geradas, relatorio = set(), [], []
    for p in pecas:
        arte = recortar(abrir(p["caminho"]), bool(p.get("remover_fundo", True)))
        peca, escala = gerar_peca(arte, float(p.get("girar") or 0), float(p["largura_cm"]),
                                  float(p["altura_cm"]), p.get("modo", "ajustar"), dpi)
        nome = nome_seguro(p["nome"], usados)
        salvar_tiff(peca, pasta_saida / f"{nome}.tif", dpi)
        na_folha = aparar(peca)
        if largura_max and na_folha.width > largura_max:
            raise ValueError(f"a peça '{p['nome']}' ({px_cm(na_folha.width, dpi):.1f} cm de arte) não cabe "
                             f"na folha de {largura_folha_cm} cm")
        geradas.append(na_folha)
        relatorio.append({"nome": nome, "largura_cm": round(px_cm(peca.width, dpi), 2),
                          "altura_cm": round(px_cm(peca.height, dpi), 2),
                          "na_montagem_cm": [round(px_cm(na_folha.width, dpi), 2), round(px_cm(na_folha.height, dpi), 2)],
                          "pixels": f"{peca.width}x{peca.height}", "ampliacao": round(escala, 2),
                          "dpi_efetivo": round(dpi / escala) if escala else dpi})

    posicoes, larg, alt = posicionar([g.size for g in geradas], espaco, largura_max)
    montagem = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    for g, pos in zip(geradas, posicoes):
        montagem.alpha_composite(g, pos)
    salvar_tiff(montagem, pasta_saida / "montagem.tif", dpi)

    previa = Image.new("RGBA", montagem.size, (225, 225, 225, 255))
    previa.alpha_composite(montagem)
    d = ImageDraw.Draw(previa)
    for g, (x, y) in zip(geradas, posicoes):
        d.rectangle([x, y, x + g.width - 1, y + g.height - 1], outline=(230, 40, 40, 255), width=max(2, dpi // 50))
    previa.thumbnail((2400, 2400), Image.LANCZOS)
    previa.convert("RGB").save(pasta_saida / "montagem_previa.png")

    return {"montagem": {"largura_cm": round(px_cm(larg, dpi), 2), "altura_cm": round(px_cm(alt, dpi), 2),
                         "pixels": f"{larg}x{alt}", "dpi": dpi},
            "pecas": relatorio}
