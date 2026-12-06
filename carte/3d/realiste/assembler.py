"""Assemble le prototype autonome de la vue 3D réaliste.

Lit la cuisson (geometrie.bin, albedo.jpg, lumieres.png, lumieres.json, produits par cuire_blender.py) dans
carte/realiste/ de la configuration, ou dans --cuisson, et écrit genere/realiste/prototype.html : three.js, la
géométrie et les images embarqués en base64, aucun accès réseau. Les planches du canevas sont prises dans cette page.

Avec matieres.bin (exporter_matieres.py) et le dossier grain/ dans la cuisson, la page reçoit aussi des textures de
détail répétées en mètres réels : la photo de chaque matière passée en niveaux de gris, divisée par sa moyenne, qui
module l'albédo de l'atlas. Le détail ne dépend plus de la résolution de l'atlas. grain/ (une image de 512 px par
rôle et grain.json) est écrit une fois par --textures dossier (photos et sources.json, voir cuire_blender.py), puis
relu là à chaque assemblage : les photos d'origine ne sont plus nécessaires.

Usage : python carte/3d/realiste/assembler.py [--cuisson dossier] [--sortie fichier] [--textures dossier]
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

VERSION = "0.2.0"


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


# rôles des textures de détail, dans l'ordre des octets de matieres.bin (exporter_matieres.py)
ROLES = ["", "parquet", "carrelage", "enduit", "tissu_canape", "linge", "tapis", "bois"]
COTE_DETAIL = 512


def preparer_grain(dossier, cuisson):
    """Écrit cuisson/grain/ : une image de détail par rôle (luminance linéaire de la photo divisée par sa moyenne,
    codée 0,5 = 1, réduite à COTE_DETAIL px en gardant le raccord, la photo étant répétée avant réduction, rangée
    bas en haut comme les UV) et grain.json (rôles, côté, taille réelle de chaque photo en mètres, source)."""
    import numpy as np
    from PIL import Image
    src = json.loads((dossier / "sources.json").read_text(encoding="utf-8"))
    grain = cuisson / "grain"
    grain.mkdir(exist_ok=True)
    tailles, sources = [], []
    for role in ROLES[1:]:
        e = src[role]
        im = np.asarray(Image.open(dossier / e["fichier"]).convert("RGB"), np.float32) / 255
        lin = np.where(im <= 0.04045, im / 12.92, ((im + 0.055) / 1.055) ** 2.4)
        lum = lin @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        d = np.clip(lum / max(float(lum.mean()), 1e-4) * 0.5, 0, 1)
        h, w = d.shape
        triple = Image.fromarray(np.tile(d * 255, (3, 3)).astype(np.uint8))
        triple = triple.resize((COTE_DETAIL * 3, COTE_DETAIL * 3), Image.LANCZOS)
        tuile = triple.crop((COTE_DETAIL, COTE_DETAIL, 2 * COTE_DETAIL, 2 * COTE_DETAIL))
        tuile = tuile.transpose(Image.FLIP_TOP_BOTTOM)
        tuile.save(grain / f"{role}.jpg", "JPEG", quality=88)
        tailles.append([round(v / 1000, 4) for v in e["dimensions_mm"]])
        sources.append({k: e[k] for k in ("asset", "page", "licence", "auteurs") if k in e})
    (grain / "grain.json").write_text(json.dumps(
        {"roles": ROLES, "cote": COTE_DETAIL, "tailles": tailles, "sources": sources}, ensure_ascii=False, indent=1)
        + "\n", encoding="utf-8", newline="\n")


def details(cuisson):
    """Textures de détail de la page, lues dans cuisson/grain/ (None s'il manque)."""
    grain = cuisson / "grain"
    if not (grain / "grain.json").exists():
        return None
    g = json.loads((grain / "grain.json").read_text(encoding="utf-8"))
    images = [b64((grain / f"{r}.jpg").read_bytes()) for r in g["roles"][1:]]
    return {"roles": g["roles"], "cote": g["cote"], "tailles": g["tailles"], "images": images}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cuisson", default=None)
    ap.add_argument("--sortie", default=None)
    ap.add_argument("--textures", default=None)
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
    mat = (cuisson / "matieres.bin").read_bytes() if (cuisson / "matieres.bin").exists() else None
    if args.textures:
        preparer_grain(Path(args.textures), cuisson)
    det = details(cuisson) if mat else None
    if det:
        memoire += len(ROLES) * COTE_DETAIL ** 2 * 4 / 3 / 1048576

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
        "matieres": b64(mat) if det else None, "details": det,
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
          f"textures en mémoire environ {memoire:.0f} Mo, meubles {meubles['version']}, "
          f"détail {'oui' if det else 'non'}")


if __name__ == "__main__":
    main()
