"""Prépare la scène de la vue 3D réaliste à partir du plan de la configuration.

Lit pieces.json, meubles.json et lampes.json dans carte/ de la configuration (ASSISTANT_VOCAL_CONFIG, sinon config/)
et écrit genere/realiste/scene.json : murs, linteaux, sols, seuils, plinthes, fenêtres, meubles avec leur forme et leur
matière, lampes. Ce fichier est la seule entrée de cuire_blender.py, qui tourne dans Blender (sur la machine de calcul)
sans rien importer du dépôt.

Usage : python carte/3d/realiste/preparer.py [--sortie dossier]
"""
import argparse
import json
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
import generer_3d as g3  # noqa: E402  (murs, aire_signee, trianguler, et maison pour la configuration)

PLINTHE_H, PLINTHE_EP = 0.08, 0.012

# Forme et matière déduites du nom d'un meuble quand meubles.json ne les donne pas (clés « forme » et « matiere »).
# Mots génériques seulement : rien d'un logement réel ici.
FORMES = [
    ("etagere", "etagere", "bois_clair"),
    ("baignoire", "baignoire", "ceramique"),
    ("wc", "wc", "ceramique"),
    ("lits_superposes", "lits_superposes", "bois_clair"),
    ("canape", "canape", "tissu"),
    ("meridienne", "canape", "tissu"),
    ("lit", "lit", "linge"),
    ("chevet", "caisson", "bois"),
    ("commode", "commode", "bois"),
    ("armoire", "armoire", "bois_clair"),
    ("table", "table", "bois"),
    ("bureau", "table", "bois"),
    ("ilot", "cuisine", "laque"),
    ("plan_travail", "cuisine", "laque"),
    ("refrigerateur", "frigo", "laque"),
    ("meuble_tv", "caisson_pieds", "laque"),
    ("television", "tele", "ecran"),
    ("barre_son", "enceinte", "noir_mat"),
    ("enceinte", "enceinte", "noir_mat"),
    ("lave_linge", "hublot", "laque"),
    ("seche_linge", "hublot", "laque"),
    ("lavabo", "lavabo", "ceramique"),
    ("douche", "receveur", "ceramique"),
    ("pilier", "pave", "platre"),
]
SOLS = {"sejour": "parquet", "circulation": "parquet", "chambre": "parquet", "salle_de_bain": "carrelage",
        "exterieur": "carrelage"}
# Réglages facultatifs d'un meuble, transmis tels quels : chaises ou tapis refusés (false), couleurs du tapis et du plan
REGLAGES = ("chaises", "tapis", "couleur_tapis", "couleur_plan")


def forme_de(meuble):
    if meuble.get("forme"):
        return meuble["forme"], meuble.get("matiere", "mat")
    ident = meuble["id"]
    for mot, forme, matiere in FORMES:
        if mot in ident:
            return forme, meuble.get("matiere", matiere)
    return "pave", meuble.get("matiere", "mat")


def plinthes(pieces, ouvertures):
    """Plinthes le long de l'intérieur de chaque pièce, coupées aux ouvertures."""
    boites = []
    for p in pieces:
        if p["type"] == "exterieur":
            continue
        poly = p["polygone"]
        sens = 1 if g3.aire_signee(poly) > 0 else -1
        for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
            horiz = abs(y1 - y2) < 1e-6
            if horiz:
                c, a, b = y1, min(x1, x2), max(x1, x2)
                interieur = 1 if (x2 - x1) * sens > 0 else -1
            else:
                c, a, b = x1, min(y1, y2), max(y1, y2)
                interieur = -1 if (y2 - y1) * sens > 0 else 1
            # bord partagé avec une pièce voisine sans mur (passage ouvert) : pas de plinthe
            trous = []
            for o in ouvertures:
                (u1, v1), (u2, v2) = o["segment"]
                oh = abs(v1 - v2) < 1e-6
                if oh != horiz:
                    continue
                oc, oa, ob = (v1, min(u1, u2), max(u1, u2)) if oh else (u1, min(v1, v2), max(v1, v2))
                if abs(oc - c) < 0.2 and ob > a and oa < b:
                    trous.append((oa, ob))
            trous.sort()
            debut = a
            morceaux = []
            for ta, tb in trous:
                if ta > debut:
                    morceaux.append((debut, ta))
                debut = max(debut, tb)
            if debut < b:
                morceaux.append((debut, b))
            for ma, mb in morceaux:
                if mb - ma < 0.05:
                    continue
                c0, c1 = sorted((c, c + interieur * PLINTHE_EP))
                boite = (ma, c0, mb, c1) if horiz else (c0, ma, c1, mb)
                boites.append([round(v, 4) for v in boite] + [0.0, PLINTHE_H])
    return boites


def passages_ouverts(pieces, ouvertures):
    """Bords communs à deux pièces que generer_3d perce (ouverture sans porte) : rien à faire, le mur y est absent."""
    return [o for o in ouvertures if not o.get("porte")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sortie", default=None, help="dossier de sortie (genere/realiste/ de la configuration par défaut)")
    args = ap.parse_args()
    carte = g3.CARTE
    pieces = json.loads((carte / "pieces.json").read_text(encoding="utf-8"))
    meubles = json.loads((carte / "meubles.json").read_text(encoding="utf-8"))
    lampes = json.loads((carte / "lampes.json").read_text(encoding="utf-8"))
    h = meubles["hauteur_plafond"]
    ouvertures = meubles.get("ouvertures", [])
    fenetres = meubles.get("fenetres", [])
    b_murs, b_linteaux = g3.murs(pieces["pieces"], ouvertures, h)
    scene = {
        "version": meubles["version"], "date": pieces.get("date"), "hauteur": h, "epaisseur_murs": g3.EP,
        "linteau": g3.LINTEAU, "emprise": pieces["repere"]["emprise"],
        "murs": b_murs, "linteaux": b_linteaux,
        "pieces": [{"id": p["id"], "type": p["type"], "sol": p.get("sol") or SOLS.get(p["type"], "parquet"),
                    "teinte": p.get("teinte") or pieces.get("teinte_parquet"),
                    "polygone": p["polygone"], "triangles": g3.trianguler(p["polygone"])} for p in pieces["pieces"]],
        "ouvertures": ouvertures,
        "fenetres": fenetres,
        "plinthes": plinthes(pieces["pieces"], ouvertures),
        "meubles": [],
        "lampes": [{"entite": l["entite"], "type": l["type"], "xyz": l["xyz"], "piece": l.get("piece")}
                   for l in lampes["lampes"]],
        "groupes": lampes.get("groupes", {}),
    }
    for m in meubles["meubles"]:
        forme, matiere = forme_de(m)
        scene["meubles"].append({"id": m["id"], "piece": m.get("piece"), "boite": m["boite"], "couleur": m["couleur"],
                                 "forme": forme, "matiere": matiere, **{k: m[k] for k in REGLAGES if k in m}})
    sortie = Path(args.sortie) if args.sortie else g3.maison.chemin("genere/realiste")
    sortie.mkdir(parents=True, exist_ok=True)
    with open(sortie / "scene.json", "w", encoding="utf-8", newline="") as f:
        json.dump(scene, f, ensure_ascii=False, indent=1)
    print(f"scene.json : {len(b_murs)} pans de mur, {len(scene['plinthes'])} plinthes, {len(fenetres)} fenêtres, "
          f"{len(scene['meubles'])} meubles, {len(scene['lampes'])} lampes -> {sortie}")


if __name__ == "__main__":
    main()
