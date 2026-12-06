"""Recomposition « vue fixe à deux images » à partir du rendu de rendu_fixe.py.

L'image éteinte est un étalonnage de l'image allumée (assombrie, désaturée, teintée bleu nuit). Chaque pièce
allumée est révélée à travers un masque doux : son polygone projeté à l'écran, flouté. La teinte d'une lampe en
couleur se ferait en multipliant la zone révélée par cette couleur. C'est ce que ferait une toile 2D dans la page,
sans WebGL.

Usage : python carte/3d/realiste/recomposer_fixe.py dossier_du_rendu --pieces id1,id2 [--sortie fichier.png]
        (sans --pieces : les pièces de type séjour)
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dossier")
    ap.add_argument("--pieces", default="")
    ap.add_argument("--sortie", default=None)
    ap.add_argument("--flou", type=float, default=28)
    a = ap.parse_args()
    d = Path(a.dossier)
    allume = Image.open(d / "fixe_allume.png").convert("RGB")
    ecran = json.loads((d / "pieces_ecran.json").read_text(encoding="utf-8"))
    ids = [p for p in a.pieces.split(",") if p] or [k for k, v in ecran.items() if v.get("type") == "sejour"]
    on = np.asarray(allume, np.float32) / 255
    gris = on @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    eteint = (0.35 * on + 0.65 * gris[..., None]) * np.array([0.30, 0.40, 0.62], np.float32) * 0.55
    masque = Image.new("L", allume.size, 0)
    trace = ImageDraw.Draw(masque)
    for i in ids:
        trace.polygon([tuple(p) for p in ecran[i]["polygone"]], fill=255)
    # la lumière déborde un peu sur les murs qui bordent la pièce : masque dilaté puis flouté
    masque = masque.filter(ImageFilter.MaxFilter(31)).filter(ImageFilter.GaussianBlur(a.flou))
    m = np.asarray(masque, np.float32)[..., None] / 255
    res = eteint * (1 - m) + on * m
    sortie = Path(a.sortie) if a.sortie else d / "fixe_compose.png"
    Image.fromarray(np.clip(res * 255 + 0.5, 0, 255).astype(np.uint8)).save(sortie)
    Image.fromarray(np.clip(eteint * 255 + 0.5, 0, 255).astype(np.uint8)).save(d / "fixe_eteint.png")
    print(sortie, "pièces allumées :", ", ".join(ids))


if __name__ == "__main__":
    main()
