#!/usr/bin/env python3
"""POC: gera um TIFF por peça, no tamanho exato em cm, e uma montagem final com todas juntas.

Uso:
  python3 montar_patchwork.py            # lê pecas.json
  python3 montar_patchwork.py outro.json

Cada peça em pecas.json tem:
  arquivo      imagem de origem
  largura_cm   largura final da peça
  altura_cm    altura final da peça
  modo         "ajustar"  -> cabe inteira na área, sem distorcer (sobra fica transparente)
               "esticar"  -> preenche a área exata, distorcendo se a proporção for diferente
               "cortar"   -> preenche a área exata sem distorcer, cortando o excesso
  girar        graus (anti-horário) aplicados antes de dimensionar; 0 = sem giro

Opções gerais:
  dpi                    resolução (300 é o padrão de mercado para estampa)
  espaco_entre_pecas_cm  margem entre as peças na montagem
  largura_folha_cm       largura máxima da folha (ex.: 58 para rolo DTF); null = tudo numa linha
  remover_fundo          true deixa o fundo branco transparente
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from gerar_tiff import remover_fundo_branco

CM_POR_POLEGADA = 2.54


def cm_px(cm: float, dpi: int) -> int:
    return round(cm / CM_POR_POLEGADA * dpi)


def px_cm(px: int, dpi: int) -> float:
    return px / dpi * CM_POR_POLEGADA


def preparar_peca(cfg: dict, dpi: int, remover_fundo: bool) -> tuple[Image.Image, float]:
    img = Image.open(cfg["arquivo"])
    img = remover_fundo_branco(img, 40) if remover_fundo else img.convert("RGBA")

    # recorta o fundo vazio em volta da arte, para que o tamanho em cm seja o da arte
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)

    if cfg.get("girar"):
        img = img.rotate(cfg["girar"], expand=True, resample=Image.BICUBIC)
        img = img.crop(img.getbbox())

    alvo = (cm_px(cfg["largura_cm"], dpi), cm_px(cfg["altura_cm"], dpi))
    modo = cfg.get("modo", "ajustar")

    if modo == "esticar":
        escala = max(alvo[0] / img.width, alvo[1] / img.height)
        peca = img.resize(alvo, Image.LANCZOS)
    elif modo == "cortar":
        escala = max(alvo[0] / img.width, alvo[1] / img.height)
        peca = ImageOps.fit(img, alvo, Image.LANCZOS)
    elif modo == "ajustar":
        escala = min(alvo[0] / img.width, alvo[1] / img.height)
        arte = img.resize((round(img.width * escala), round(img.height * escala)), Image.LANCZOS)
        peca = Image.new("RGBA", alvo, (0, 0, 0, 0))
        peca.paste(arte, ((alvo[0] - arte.width) // 2, (alvo[1] - arte.height) // 2), arte)
    else:
        raise ValueError(f"modo desconhecido: {modo}")

    return peca, escala


def posicionar(pecas: list[Image.Image], espaco: int, largura_max: int | None) -> tuple[list, int, int]:
    """Coloca as peças em linhas (da esquerda para a direita), quebrando quando passa da largura."""
    posicoes, x, y, altura_linha, largura_total = [], espaco, espaco, 0, 0
    for p in pecas:
        if largura_max and x > espaco and x + p.width + espaco > largura_max:
            x, y, altura_linha = espaco, y + altura_linha + espaco, 0
        posicoes.append((x, y))
        x += p.width + espaco
        altura_linha = max(altura_linha, p.height)
        largura_total = max(largura_total, x)
    largura = largura_max or largura_total
    return posicoes, largura, y + altura_linha + espaco


def main() -> None:
    config = Path(sys.argv[1] if len(sys.argv) > 1 else "pecas.json")
    cfg = json.loads(config.read_text(encoding="utf-8"))
    dpi = cfg.get("dpi", 300)
    saida = Path(cfg.get("saida", "saida"))
    saida.mkdir(exist_ok=True)

    pecas = []
    for item in cfg["pecas"]:
        peca, escala = preparar_peca(item, dpi, cfg.get("remover_fundo", True))
        caminho = saida / f"{item['nome']}.tif"
        peca.save(caminho, format="TIFF", dpi=(dpi, dpi), compression="tiff_lzw")
        print(f"{caminho}: {px_cm(peca.width, dpi):.1f} x {px_cm(peca.height, dpi):.1f} cm "
              f"({peca.width}x{peca.height}px, modo {item.get('modo', 'ajustar')}, ampliação {escala:.1f}x)")
        if escala > 2:
            print("  aviso: ampliação acima de 2x; a nitidez cai. Use uma imagem original maior ou upscale por IA.")
        pecas.append(peca)

    espaco = cm_px(cfg.get("espaco_entre_pecas_cm", 1), dpi)
    largura_folha = cfg.get("largura_folha_cm")
    largura_max = cm_px(largura_folha, dpi) if largura_folha else None
    for item, p in zip(cfg["pecas"], pecas):
        if largura_max and p.width + 2 * espaco > largura_max:
            sys.exit(f"erro: a peça '{item['nome']}' ({item['largura_cm']} cm) não cabe na folha de {largura_folha} cm")

    posicoes, larg, alt = posicionar(pecas, espaco, largura_max)
    montagem = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    for p, pos in zip(pecas, posicoes):
        montagem.paste(p, pos, p)

    final = saida / "montagem.tif"
    montagem.save(final, format="TIFF", dpi=(dpi, dpi), compression="tiff_lzw")
    print(f"{final}: {px_cm(larg, dpi):.1f} x {px_cm(alt, dpi):.1f} cm ({larg}x{alt}px @ {dpi} dpi)")

    # prévia leve para conferência: fundo cinza e contorno da área de cada peça
    previa = Image.new("RGBA", montagem.size, (200, 200, 200, 255))
    previa.alpha_composite(montagem)
    d = ImageDraw.Draw(previa)
    for p, (x, y) in zip(pecas, posicoes):
        d.rectangle([x, y, x + p.width - 1, y + p.height - 1], outline=(255, 0, 0, 255), width=max(2, dpi // 50))
    previa.thumbnail((2000, 2000))
    previa.convert("RGB").save(saida / "montagem_previa.png")
    print(f"{saida / 'montagem_previa.png'}: prévia (contorno vermelho = área em cm de cada peça)")


if __name__ == "__main__":
    main()
