"""Matière de chaque sommet de geometrie.bin, pour les textures de détail répétées de la page.

Relit maison.blend écrit par cuire_blender.py (--blend), calcule la clé de chaque sommet comme ecrire_geometrie
(position, normale, UV de l'atlas, genre, objet) et retrouve chaque sommet de geometrie.bin par sa clé, pas par son
rang : le maillage enregistré à la fin du précalcul peut différer de quelques sommets de celui exporté, ce qui décale
tout l'ordre de np.unique. Un sommet sans clé identique est retrouvé par position, genre et objet. Écrit
matieres.bin : un octet par sommet de geometrie.bin, l'indice du rôle dans ROLES (0 : pas de texture de détail).
Ne relance aucun précalcul.

Usage : blender -b maison.blend --python carte/3d/realiste/exporter_matieres.py -- --sortie dossier
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import bpy
import numpy as np

# rôle de détail par préfixe du nom des matériaux de cuire_blender.py (genre_couleur)
ROLES = ["", "parquet", "carrelage", "enduit", "tissu_canape", "linge", "tapis", "bois"]
PREFIXES = {"parquet": "parquet", "carrelage": "carrelage", "platre": "enduit", "tissu": "tissu_canape",
            "linge": "linge", "tapis": "tapis", "bois": "bois", "bois_clair": "bois"}

ap = argparse.ArgumentParser()
ap.add_argument("--sortie", required=True)
A = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
SORTIE = Path(A.sortie)

me = bpy.data.objects["maison"].data
me.calc_loop_triangles()
try:
    nor = np.zeros(len(me.loops) * 3, dtype=np.float32)
    me.corner_normals.foreach_get("vector", nor)
except AttributeError:
    me.calc_normals_split()
    nor = np.zeros(len(me.loops) * 3, dtype=np.float32)
    me.loops.foreach_get("normal", nor)
nor = nor.reshape(-1, 3)
co = np.zeros(len(me.vertices) * 3, dtype=np.float32)
me.vertices.foreach_get("co", co)
co = co.reshape(-1, 3)
uvs = np.zeros(len(me.loops) * 2, dtype=np.float32)
me.uv_layers["atlas"].data.foreach_get("uv", uvs)
uvs = uvs.reshape(-1, 2)
genre = np.zeros(len(me.polygons), dtype=np.int32)
me.attributes["genre"].data.foreach_get("value", genre)
objet = np.zeros(len(me.polygons), dtype=np.int32)
me.attributes["objet"].data.foreach_get("value", objet)
mat = np.zeros(len(me.polygons), dtype=np.int32)
me.polygons.foreach_get("material_index", mat)
lv = np.zeros(len(me.loops), dtype=np.int32)
me.loops.foreach_get("vertex_index", lv)
tl = np.zeros(len(me.loop_triangles) * 3, dtype=np.int32)
me.loop_triangles.foreach_get("loops", tl)
tp = np.zeros(len(me.loop_triangles), dtype=np.int32)
me.loop_triangles.foreach_get("polygon_index", tp)
lp = np.repeat(tp, 3)

# même boîte que ecrire_geometrie : relue dans l'en-tête de geometrie.bin pour quantifier pareil
with open(SORTIE / "geometrie.bin", "rb") as f:
    tete = f.read(12)
    ent = json.loads(f.read(struct.unpack("<I", tete[8:12])[0]).decode("utf-8"))
mini, maxi = np.array(ent["boite"][0], np.float32), np.array(ent["boite"][1], np.float32)
etendue = np.maximum(maxi - mini, 1e-6)
qpos = np.round((co[lv[tl]] - mini) / etendue * 65535).astype(np.uint16)
qnor = np.round(np.clip(nor[tl], -1, 1) * 127).astype(np.int8)
quv = np.round(np.clip(uvs[tl], 0, 1) * 65535).astype(np.uint16)
qg = np.stack([genre[lp].clip(0, 255), objet[lp].clip(0, 255)], 1).astype(np.uint8)
cle = np.concatenate([qpos.view(np.uint8).reshape(-1, 6), qnor.view(np.uint8).reshape(-1, 3),
                      quv.view(np.uint8).reshape(-1, 4), qg], 1)
role_mat = np.zeros(max(1, len(me.materials)), dtype=np.uint8)
for i, m in enumerate(me.materials):
    prefixe = m.name.rsplit("_", 1)[0] if m else ""
    r = PREFIXES.get(prefixe)
    role_mat[i] = ROLES.index(r) if r else 0
role_coin = role_mat[mat[lp]]
complete, court_ = {}, {}
for k, r, c in zip(cle, role_coin, np.concatenate([qpos.view(np.uint8).reshape(-1, 6), qg], 1)):
    complete.setdefault(k.tobytes(), r)
    court_.setdefault(c.tobytes(), r)

# sommets de geometrie.bin, dans leur ordre
with open(SORTIE / "geometrie.bin", "rb") as f:
    f.seek(12 + struct.unpack("<I", tete[8:12])[0])
    n = ent["sommets"]
    fpos = np.frombuffer(f.read(n * 6), np.uint8).reshape(n, 6)
    fnor = np.frombuffer(f.read(n * 4), np.uint8).reshape(n, 4)[:, :3]
    fuv = np.frombuffer(f.read(n * 4), np.uint8).reshape(n, 4)
    fgo = np.frombuffer(f.read(n * 2), np.uint8).reshape(n, 2)
fcle = np.concatenate([fpos, fnor, fuv, fgo], 1)
fcourt = np.concatenate([fpos, fgo], 1)
par_sommet = np.zeros(n, dtype=np.uint8)
exacts = repli = 0
for i in range(n):
    r = complete.get(fcle[i].tobytes())
    if r is not None:
        exacts += 1
    else:
        r = court_.get(fcourt[i].tobytes(), 0)
        repli += 1
    par_sommet[i] = r
(SORTIE / "matieres.bin").write_bytes(par_sommet.tobytes())
compte = np.bincount(par_sommet, minlength=len(ROLES))
print(f"matieres.bin : {exacts} sommets retrouvés par clé, {repli} par position ;",
      ", ".join(f"{ROLES[i] or 'aucune'} {c}" for i, c in enumerate(compte)), flush=True)
