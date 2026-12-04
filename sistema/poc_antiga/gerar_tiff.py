#!/usr/bin/env python3
"""Converte uma arte em TIFF pronto para impressão, no tamanho em centímetros.

Exemplos:
  python3 gerar_tiff.py arte.jpeg --largura 20
  python3 gerar_tiff.py arte.jpeg --altura 30 --dpi 300 --remover-fundo
  python3 gerar_tiff.py arte.jpeg --largura 20 --altura 25   # encaixa sem distorcer, centraliza

Informe a largura, a altura ou as duas. Com só uma medida, a outra segue a proporção.
Com as duas, a arte é encaixada dentro da área e centralizada (sem distorção).
"""
import argparse
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

CM_POR_POLEGADA = 2.54


def cm_para_px(cm: float, dpi: int) -> int:
    return round(cm / CM_POR_POLEGADA * dpi)


def remover_fundo_branco(img: Image.Image, tolerancia: int) -> Image.Image:
    """Torna transparente o fundo claro ligado às bordas (flood fill a partir das bordas).
    Áreas claras DENTRO da arte (ex.: escamas creme) são preservadas."""
    rgb = img.convert("RGB")
    preenchida = rgb.copy()
    marcador = (255, 0, 255)
    w, h = rgb.size
    passo = max(1, min(w, h) // 50)
    pontos = [(x, 0) for x in range(0, w, passo)] + [(x, h - 1) for x in range(0, w, passo)]
    pontos += [(0, y) for y in range(0, h, passo)] + [(w - 1, y) for y in range(0, h, passo)]
    for p in pontos:
        if preenchida.getpixel(p) != marcador:
            ImageDraw.floodfill(preenchida, p, marcador, thresh=tolerancia)
    diff = ImageChops.difference(rgb, preenchida).convert("L")
    fundo = diff.point(lambda v: 255 if v > 0 else 0)
    alpha = ImageChops.invert(fundo)
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alpha)
    return rgba


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("entrada")
    ap.add_argument("--largura", type=float, help="largura final em cm")
    ap.add_argument("--altura", type=float, help="altura final em cm")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--remover-fundo", action="store_true", help="fundo branco vira transparente")
    ap.add_argument("--tolerancia", type=int, default=40, help="tolerância do fundo branco (0-255)")
    ap.add_argument("--saida", help="arquivo .tif de saída")
    a = ap.parse_args()

    if not a.largura and not a.altura:
        ap.error("informe --largura e/ou --altura em cm")

    img = Image.open(a.entrada)
    img = remover_fundo_branco(img, a.tolerancia) if a.remover_fundo else img.convert("RGB")
    w0, h0 = img.size

    if a.largura and a.altura:
        cw, ch = cm_para_px(a.largura, a.dpi), cm_para_px(a.altura, a.dpi)
        escala = min(cw / w0, ch / h0)
    elif a.largura:
        escala = cm_para_px(a.largura, a.dpi) / w0
    else:
        escala = cm_para_px(a.altura, a.dpi) / h0

    nova = img.resize((round(w0 * escala), round(h0 * escala)), Image.LANCZOS)

    if a.largura and a.altura:
        fundo = (0, 0, 0, 0) if nova.mode == "RGBA" else (255, 255, 255)
        tela = Image.new(nova.mode, (cw, ch), fundo)
        tela.paste(nova, ((cw - nova.width) // 2, (ch - nova.height) // 2))
        nova = tela

    saida = Path(a.saida) if a.saida else Path(a.entrada).with_suffix(".tif")
    nova.save(saida, format="TIFF", dpi=(a.dpi, a.dpi), compression="tiff_lzw")

    larg_cm = nova.width / a.dpi * CM_POR_POLEGADA
    alt_cm = nova.height / a.dpi * CM_POR_POLEGADA
    print(f"{saida}: {nova.width}x{nova.height}px @ {a.dpi} dpi = {larg_cm:.2f} x {alt_cm:.2f} cm "
          f"({nova.mode}, ampliação {escala:.1f}x)")
    if escala > 2:
        print("  aviso: ampliação acima de 2x; pode perder nitidez. Considere um upscale por IA antes.")


if __name__ == "__main__":
    main()
