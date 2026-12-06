"""Assemble le prototype autonome de la vue 3D réaliste.

Lit la cuisson (geometrie.bin, albedo.jpg, lumieres.png, lumieres.json, produits par cuire_blender.py) dans
carte/realiste/ de la configuration, ou dans --cuisson, et écrit genere/realiste/prototype.html : three.js, la
géométrie et les images embarqués en base64, aucun accès réseau. Les planches du canevas sont prises dans cette page.

Usage : python carte/3d/realiste/assembler.py [--cuisson dossier] [--sortie fichier]
"""
import argparse
import base64
import json
import struct
import sys
from datetime import date
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
import generer_3d as g3  # noqa: E402

VERSION = "0.1.0"


def taille_image(octets):
    """(largeur, hauteur) d'un PNG ou d'un JPEG, sans bibliothèque."""
    if octets[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", octets[16:24])
    i = 2
    while i < len(octets):
        if octets[i] != 0xFF:
            i += 1
            continue
        marque = octets[i + 1]
        longueur = struct.unpack(">H", octets[i + 2:i + 4])[0]
        if marque in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", octets[i + 5:i + 9])
            return w, h
        i += 2 + longueur
    raise ValueError("image inconnue")


def b64(o):
    return base64.b64encode(o).decode("ascii")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cuisson", default=None)
    ap.add_argument("--sortie", default=None)
    args = ap.parse_args()
    cuisson = Path(args.cuisson) if args.cuisson else g3.CARTE / "realiste"
    sortie = Path(args.sortie) if args.sortie else g3.maison.chemin("genere/realiste/prototype.html")
    pieces = json.loads((g3.CARTE / "pieces.json").read_text(encoding="utf-8"))
    lampes = json.loads((g3.CARTE / "lampes.json").read_text(encoding="utf-8"))
    meubles = json.loads((g3.CARTE / "meubles.json").read_text(encoding="utf-8"))
    geo = (cuisson / "geometrie.bin").read_bytes()
    alb = (cuisson / "albedo.jpg").read_bytes()
    lum = (cuisson / "lumieres.png").read_bytes()
    man = json.loads((cuisson / "lumieres.json").read_text(encoding="utf-8"))
    (la, ha), (ll, hl) = taille_image(alb), taille_image(lum)
    memoire = (la * ha * 4 * 4 / 3 + ll * hl * 4) / 1048576

    # lampes des planches, choisies par type de pièce et de lampe (rien d'un logement en dur)
    types = {p["id"]: p["type"] for p in pieces["pieces"]}
    sejour = [l for l in lampes["lampes"] if types.get(l.get("piece")) == "sejour"]
    a_poser = [l for l in sejour if l["type"] == "lampe"]
    couleur = (a_poser or sejour or lampes["lampes"])[0]
    proche = sorted((l for l in sejour if l is not couleur and l["type"] == "suspension"),
                    key=lambda l: (l["xyz"][0] - couleur["xyz"][0]) ** 2 + (l["xyz"][1] - couleur["xyz"][1]) ** 2)
    donnees = {
        "version": VERSION,
        "emprise": pieces["repere"]["emprise"],
        "lampes": [{"entite": l["entite"], "nom": l["nom"], "type": l["type"], "piece": l.get("piece"), "xyz": l["xyz"]}
                   for l in lampes["lampes"]],
        "groupes": lampes.get("groupes", {}),
        "lumieres": man,
        "planches": {"soir": [l["entite"] for l in sejour if l["type"] != "plafonnier"] or [couleur["entite"]],
                     "couleur": couleur["entite"], "couleur_chaud": [l["entite"] for l in proche[:1]]},
        "memoire_textures_mo": memoire,
        "geometrie": b64(geo), "albedo": b64(alb), "lumieres_png": b64(lum),
        "tailles": {"geometrie": len(geo), "albedo": len(alb), "lumieres": len(lum), "page": 0},
    }
    modele = (ICI / "prototype_modele.html").read_text(encoding="utf-8")
    three = (ICI.parent / "vendor" / "three.module.min.js").read_text(encoding="utf-8")
    import re
    m = re.search(r"export\s*\{([^}]*)\}\s*;?\s*$", three)
    paires = [e.strip().split(" as ") for e in m.group(1).split(",")]
    three = three[:m.start()] + "window.THREE={" + ",".join(f"{p[-1]}:{p[0]}" for p in paires) + "};"
    jour = date.fromtimestamp((cuisson / "lumieres.png").stat().st_mtime).strftime("%d/%m/%Y")

    def page(d):
        return (modele.replace("/*THREE*/", three.replace("</script", "<\\/script"))
                      .replace("/*DONNEES*/", json.dumps(d, ensure_ascii=False).replace("</", "<\\/"))
                      .replace("{{VERSION}}", VERSION).replace("{{DATE}}", jour))
    texte = page(donnees)
    donnees["tailles"]["page"] = len(texte.encode("utf-8"))
    texte = page(donnees)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with open(sortie, "w", encoding="utf-8", newline="") as f:
        f.write(texte)
    print(f"{sortie} : {len(texte.encode('utf-8')) / 1048576:.2f} Mo (géométrie {len(geo) // 1024} Ko, albédo "
          f"{la} px {len(alb) // 1024} Ko, lumières {ll}x{hl} {len(lum) // 1024} Ko, {len(man['cartes'])} cartes), "
          f"textures en mémoire environ {memoire:.0f} Mo, meubles {meubles['version']}")


if __name__ == "__main__":
    main()
