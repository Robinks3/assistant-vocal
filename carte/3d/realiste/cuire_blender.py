"""Construit l'appartement dans Blender et précalcule son éclairage avec Cycles (vue 3D réaliste).

Tourne dans Blender 4.5 en arrière-plan, sur la machine de calcul (carte graphique) :

    blender -b --factory-startup --python cuire_blender.py -- --scene scene.json --sortie dossier [options]

Entrée : scene.json écrit par preparer.py (rien d'autre n'est lu, rien du dépôt n'est importé).
Sorties dans --sortie :
- geometrie.bin : maillage unique de l'appartement (positions, normales, UV de l'atlas, genre et objet de chaque face)
  et traits du plan bleu, format décrit dans ecrire_geometrie().
- albedo.jpg : couleur propre des surfaces (atlas, sRGB), sans lumière.
- lumieres.png : planche de cartes de lumière en RGBM (une tuile par carte : nuit, jour, puis une par lampe allumée seule
  en blanc à puissance unité), lumieres.json : ordre des tuiles et échelle de chaque carte.
- maison.blend (facultatif, --blend) : la scène, pour la regarder dans Blender.

La page recompose : couleur = albédo x (base x jour_ou_nuit + somme(couleur_lampe x luminosité x carte_lampe)), exact
puisque le transport de la lumière est linéaire par canal.

Options : --etapes construire (scène, UV et géométrie seulement, quelques secondes, sans précalcul),
--tuile 512, --albedo 2048, --echantillons 1024, --dispositif GPU ou CPU.
"""
import argparse
import json
import math
import random
import struct
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

# ---------------------------------------------------------------- arguments

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--scene", required=True)
ap.add_argument("--sortie", required=True)
ap.add_argument("--etapes", default="tout", choices=["tout", "construire"])
ap.add_argument("--tuile", type=int, default=512)
ap.add_argument("--albedo", type=int, default=2048)
ap.add_argument("--echantillons", type=int, default=1024)
ap.add_argument("--dispositif", default="GPU")
ap.add_argument("--blend", action="store_true")
ap.add_argument("--textures", default=None,
                help="dossier de textures photographiques (sources.json : rôle vers fichier, dimensions en mm, licence)")
ap.add_argument("--grain", default="atlas", choices=["atlas", "page"],
                help="page : les matières que la page texture elle-même (matieres.bin) sont cuites unies, sans motif")
ap.add_argument("--debruit", type=int, default=1, help="1 : cartes de lumière débruitées par OIDN (compositeur)")
ap.add_argument("--seulement", default="", help="cartes à cuire, séparées par des virgules (essais)")
A = ap.parse_args(argv)
S = json.loads(Path(A.scene).read_text(encoding="utf-8"))
SORTIE = Path(A.sortie).resolve()  # Blender lit un chemin relatif depuis la racine du disque
SORTIE.mkdir(parents=True, exist_ok=True)
H = S["hauteur"]
EP = S["epaisseur_murs"]
T0 = time.time()


def journal(*m):
    print(f"[{time.time() - T0:7.1f} s]", *m, flush=True)


# ---------------------------------------------------------------- scène vide

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.meshes):
    bpy.data.meshes.remove(m)
scene = bpy.context.scene
COLL = scene.collection

# ---------------------------------------------------------------- matières
# Matières procédurales (aucune texture téléchargée) : leur couleur de base sert deux fois, au rebond de la lumière
# pendant le précalcul et dans l'atlas d'albédo. Coordonnées « Object » : les objets restent à l'identité, donc
# ce sont les coordonnées du plan en mètres.

MATS = {}


def srgb_lin(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c]


def _base(nom):
    m = bpy.data.materials.new(nom)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    return m, nt, bsdf, tc


def _melange(nt, a, b, fac):
    mx = nt.nodes.new("ShaderNodeMix")
    mx.data_type = "RGBA"
    nt.links.new(fac, mx.inputs["Factor"])
    mx.inputs["A"].default_value = (*a, 1)
    mx.inputs["B"].default_value = (*b, 1)
    return mx.outputs["Result"]


def _bruit(nt, tc, echelle, detail=4.0, rugosite=0.5):
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = echelle
    n.inputs["Detail"].default_value = detail
    n.inputs["Roughness"].default_value = rugosite
    nt.links.new(tc.outputs["Object"], n.inputs["Vector"])
    return n.outputs["Fac"]


def _plage(nt, fac, a, b):
    r = nt.nodes.new("ShaderNodeMapRange")
    r.inputs["From Min"].default_value = a
    r.inputs["From Max"].default_value = b
    nt.links.new(fac, r.inputs["Value"])
    return r.outputs["Result"]


def assombrir(c, f):
    return [v * f for v in c]


# textures photographiques facultatives (Poly Haven, CC0, voir sources.json du dossier --textures) : rôle par genre
TEXTURES = {}
if A.textures:
    _src = json.loads((Path(A.textures) / "sources.json").read_text(encoding="utf-8"))
    for _role, _e in _src.items():
        _im = bpy.data.images.load(str(Path(A.textures) / _e["fichier"]))
        TEXTURES[_role] = (_im, [d / 1000 for d in _e["dimensions_mm"]], _e["luminance_lineaire_moyenne"])
# le parquet reste procédural : à 16 texels par mètre, les lames d'une photo se perdent, celles du motif restent
ROLES = {"carrelage": "carrelage", "platre": "enduit", "tissu": "tissu_canape",
         "linge": "linge", "tapis": "tapis", "bois": "bois", "bois_clair": "bois"}
# le carrelage garde sa teinte photographique, le reste prend sa couleur (celle du meuble, noyer pour le parquet)
# avec le grain de la photo passée en niveaux de gris
TEINTE_PROPRE = ("carrelage",)
TEINTE_PARQUET = "#8A5A36"
RUGOSITE = {"parquet": 0.4, "carrelage": 0.25, "enduit": 0.9, "tissu_canape": 0.95, "linge": 0.95, "tapis": 1.0,
            "bois": 0.5}


def _photo(nt, tc, bsdf, role, c):
    im, (lx, ly), moyenne = TEXTURES[role]
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1 / lx, 1 / ly, 1 / lx)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    tx = nt.nodes.new("ShaderNodeTexImage")
    tx.image = im
    tx.projection = "BOX"
    tx.projection_blend = 0.25
    nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
    sortie = tx.outputs["Color"]
    if role not in TEINTE_PROPRE:
        if role == "parquet":
            c = srgb_lin(TEINTE_PARQUET)
        gris = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(sortie, gris.inputs["Color"])
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        mx.blend_type = "MULTIPLY"
        mx.inputs["Factor"].default_value = 1.0
        nt.links.new(gris.outputs["Val"], mx.inputs["A"])
        mx.inputs["B"].default_value = (*[min(8.0, ci / max(moyenne, 1e-3)) for ci in c], 1)
        sortie = mx.outputs["Result"]
    nt.links.new(sortie, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = RUGOSITE.get(role, 0.8)


# matières dont la page porte le grain (exporter_matieres.py, rôles des préfixes) : avec --grain page, couleur unie
GRAIN_PAGE = {"parquet": "parquet", "carrelage": "carrelage", "platre": "enduit", "tissu": "tissu_canape",
              "linge": "linge", "tapis": "tapis", "bois": "bois", "bois_clair": "bois"}
UNI = {"parquet": "#855531", "carrelage": "#D4D1CA"}


def matiere(genre, couleur="#CCCCCC"):
    cle = (genre, couleur)
    if cle in MATS:
        return MATS[cle]
    c = srgb_lin(couleur)
    m, nt, bsdf, tc = _base(f"{genre}_{couleur.strip('#')}")
    coul = bsdf.inputs["Base Color"]
    bsdf.inputs["Roughness"].default_value = 0.8
    if A.grain == "page" and genre in GRAIN_PAGE:
        coul.default_value = (*srgb_lin(UNI.get(genre, couleur) if couleur == "#CCCCCC" else couleur), 1)
        bsdf.inputs["Roughness"].default_value = RUGOSITE.get(GRAIN_PAGE[genre], 0.8)
        MATS[cle] = m
        return m
    if ROLES.get(genre) in TEXTURES:
        _photo(nt, tc, bsdf, ROLES[genre], c)
        MATS[cle] = m
        return m
    if genre == "tapis":
        genre = "tissu"
    if genre == "parquet":
        # lames de chêne de 1,2 m sur 14 cm, joints décalés, teinte variable par lame, fil du bois
        br = nt.nodes.new("ShaderNodeTexBrick")
        br.offset = 0.37
        br.inputs["Scale"].default_value = 1.0
        br.inputs["Brick Width"].default_value = 1.2
        br.inputs["Row Height"].default_value = 0.14
        br.inputs["Mortar Size"].default_value = 0.0025
        br.inputs["Bias"].default_value = 0.0
        br.inputs["Color1"].default_value = (*srgb_lin("#93603A"), 1)
        br.inputs["Color2"].default_value = (*srgb_lin("#774A2B"), 1)
        br.inputs["Mortar"].default_value = (*srgb_lin("#2E1E14"), 1)
        nt.links.new(tc.outputs["Object"], br.inputs["Vector"])
        onde = nt.nodes.new("ShaderNodeTexWave")
        onde.wave_type = "BANDS"
        onde.bands_direction = "X"
        onde.inputs["Scale"].default_value = 9.0
        onde.inputs["Distortion"].default_value = 6.0
        onde.inputs["Detail"].default_value = 3.0
        nt.links.new(tc.outputs["Object"], onde.inputs["Vector"])
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        mx.blend_type = "MULTIPLY"
        nt.links.new(_plage(nt, onde.outputs["Fac"], 0.0, 4.0), mx.inputs["Factor"])
        nt.links.new(br.outputs["Color"], mx.inputs["A"])
        mx.inputs["B"].default_value = (0.82, 0.78, 0.74, 1)
        nt.links.new(mx.outputs["Result"], coul)
        bsdf.inputs["Roughness"].default_value = 0.45
    elif genre == "carrelage":
        br = nt.nodes.new("ShaderNodeTexBrick")
        br.offset = 0.0
        br.inputs["Brick Width"].default_value = 0.3
        br.inputs["Row Height"].default_value = 0.3
        br.inputs["Mortar Size"].default_value = 0.004
        br.inputs["Color1"].default_value = (*srgb_lin("#D9D6CF"), 1)
        br.inputs["Color2"].default_value = (*srgb_lin("#CFCBC3"), 1)
        br.inputs["Mortar"].default_value = (*srgb_lin("#9C978E"), 1)
        nt.links.new(tc.outputs["Object"], br.inputs["Vector"])
        nt.links.new(br.outputs["Color"], coul)
        bsdf.inputs["Roughness"].default_value = 0.25
    elif genre in ("tissu", "linge", "feuille"):
        f = _plage(nt, _bruit(nt, tc, 60.0, 8.0, 0.7), 0.3, 0.7)
        nt.links.new(_melange(nt, assombrir(c, 0.86), c, f), coul)
        bsdf.inputs["Roughness"].default_value = 0.95
    elif genre in ("bois", "bois_clair"):
        onde = nt.nodes.new("ShaderNodeTexWave")
        onde.wave_type = "BANDS"
        onde.inputs["Scale"].default_value = 6.0
        onde.inputs["Distortion"].default_value = 8.0
        onde.inputs["Detail"].default_value = 3.0
        nt.links.new(tc.outputs["Object"], onde.inputs["Vector"])
        nt.links.new(_melange(nt, assombrir(c, 0.78), c, _plage(nt, onde.outputs["Fac"], 0.2, 0.8)), coul)
        bsdf.inputs["Roughness"].default_value = 0.55
    elif genre == "platre":
        f = _plage(nt, _bruit(nt, tc, 3.0, 6.0, 0.6), 0.35, 0.65)
        nt.links.new(_melange(nt, assombrir(c, 0.96), c, f), coul)
        bsdf.inputs["Roughness"].default_value = 0.9
    elif genre == "pierre":
        f = _plage(nt, _bruit(nt, tc, 14.0, 10.0, 0.65), 0.3, 0.7)
        nt.links.new(_melange(nt, assombrir(c, 0.9), c, f), coul)
        bsdf.inputs["Roughness"].default_value = 0.3
    elif genre == "abat_jour":
        # tissu translucide : la lumière de l'ampoule le traverse pendant le précalcul
        coul.default_value = (*c, 1)
        tr = nt.nodes.new("ShaderNodeBsdfTranslucent")
        tr.inputs["Color"].default_value = (*c, 1)
        mix = nt.nodes.new("ShaderNodeMixShader")
        mix.inputs["Fac"].default_value = 0.55
        nt.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
        nt.links.new(tr.outputs["BSDF"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], nt.nodes["Material Output"].inputs["Surface"])
    else:
        coul.default_value = (*c, 1)
        bsdf.inputs["Roughness"].default_value = {"laque": 0.3, "ecran": 0.15, "ceramique": 0.15,
                                                  "metal": 0.35}.get(genre, 0.8)
    MATS[cle] = m
    return m


# ---------------------------------------------------------------- géométrie
# Toutes les pièces de l'appartement passent par cette liste de morceaux (bmesh à l'identité) puis sont réunies en
# un seul maillage. Chaque face porte deux entiers : « genre » (0 surface, 1 mur que la page coupe à la hauteur voulue,
# 2 socle, 3 écran de télé, 10 + i diffuseur de la lampe i) et « objet » (indice dans OBJETS, pour désigner).

GENRE_SURFACE, GENRE_MUR, GENRE_SOCLE, GENRE_ECRAN, GENRE_FACADE, GENRE_LAMPE = 0, 1, 2, 3, 4, 10


def en_mur(debut):
    """Les morceaux ajoutés depuis « debut » sont coupés avec les murs (cadres, pilier, plafonniers)."""
    for k in range(debut, len(MORCEAUX)):
        bm, mat, genre, objet = MORCEAUX[k]
        if genre == GENRE_SURFACE:
            MORCEAUX[k] = (bm, mat, GENRE_MUR, objet)
OBJETS = [""]
TRAITS = []          # segments du plan bleu (a, b, catégorie), en coordonnées du plan
# catégories des traits : la page les dessine de teintes différentes (murs vifs, meubles plus pâles)
TRAIT_MUR, TRAIT_MEUBLE, TRAIT_SOL, TRAIT_LAMPE, TRAIT_PORTE = 0, 1, 2, 3, 4
TRAIT_COURANT = [TRAIT_MEUBLE]
MORCEAUX = []        # (bmesh, matière, genre, objet)


def objet_index(nom):
    if nom not in OBJETS:
        OBJETS.append(nom)
    return OBJETS.index(nom)


def traits_boite(x0, y0, x1, y1, z0, z1):
    p = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    for a, b in ((0, 1), (2, 3), (0, 2), (1, 3), (4, 5), (6, 7), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)):
        TRAITS.append((p[a], p[b], TRAIT_COURANT[0]))


def boite(x0, y0, x1, y1, z0, z1, mat, genre=GENRE_SURFACE, objet=0, biseau=0.006, segments=2, trait=True):
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    z0, z1 = sorted((z0, z1))
    if min(x1 - x0, y1 - y0, z1 - z0) <= 1e-4:
        return
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((x0 if v.co.x < 0 else x1, y0 if v.co.y < 0 else y1, z0 if v.co.z < 0 else z1))
    b = min(biseau, 0.45 * min(x1 - x0, y1 - y0, z1 - z0))
    if b > 0.0008:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=b, offset_type="OFFSET", segments=segments, profile=0.5,
                        affect="EDGES", clamp_overlap=True)
    MORCEAUX.append((bm, mat, genre, objet))
    if trait:
        traits_boite(x0, y0, x1, y1, z0, z1)


def cylindre(cx, cy, z0, z1, r0, r1, mat, genre=GENRE_SURFACE, objet=0, segments=24, ouvert=False, epaisseur=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=not ouvert, cap_tris=False, segments=segments, radius1=r0, radius2=r1,
                          depth=z1 - z0)
    for v in bm.verts:
        v.co += Vector((cx, cy, (z0 + z1) / 2))
    if ouvert and epaisseur > 0:
        bmesh.ops.solidify(bm, geom=list(bm.faces), thickness=epaisseur)
    MORCEAUX.append((bm, mat, genre, objet))


def disque(x, y, z, avant, r, ep, mat, objet=0, segments=40):
    """Disque vertical d'épaisseur ep posé sur une façade, en saillie du côté avant."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=r, radius2=r * 0.94, depth=ep)
    n = {"-x": (-1, 0, 0), "+x": (1, 0, 0), "-y": (0, -1, 0), "+y": (0, 1, 0)}[avant]
    rot = Vector((0, 0, 1)).rotation_difference(Vector(n)).to_matrix()
    for v in bm.verts:
        v.co = rot @ v.co + Vector((x, y, z)) + Vector(n) * (ep / 2)
    MORCEAUX.append((bm, mat, GENRE_SURFACE, objet))


def prisme(poly, tris, z0, z1, mat, genre=GENRE_SURFACE, objet=0):
    bm = bmesh.new()
    bas = [bm.verts.new((x, y, z0)) for x, y in poly]
    haut = [bm.verts.new((x, y, z1)) for x, y in poly]
    for a, b, c in tris:
        bm.faces.new((haut[a], haut[b], haut[c]))
        try:
            bm.faces.new((bas[c], bas[b], bas[a]))
        except ValueError:
            pass
    n = len(poly)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((bas[i], bas[j], haut[j], haut[i]))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)
    MORCEAUX.append((bm, mat, genre, objet))
    for i in range(n):
        j = (i + 1) % n
        TRAITS.append(((*poly[i], z1), (*poly[j], z1), TRAIT_SOL))


def vers_objet(bm, nom, mat, genre, objet):
    me = bpy.data.meshes.new(nom)
    lg = bm.faces.layers.int.get("genre") or bm.faces.layers.int.new("genre")
    lo = bm.faces.layers.int.get("objet") or bm.faces.layers.int.new("objet")
    for f in bm.faces:
        f[lg] = genre
        f[lo] = objet
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(nom, me)
    COLL.objects.link(ob)
    ob.data.materials.append(mat)
    return ob


# ---------------------------------------------------------------- murs, sols, socle

M_PLATRE = matiere("platre", "#ECE8E1")
M_PLINTHE = matiere("laque", "#F2F0EB")
M_SOCLE = matiere("mat", "#2A2A2C")
M_SEUIL = matiere("pierre", "#D8D4CC")
M_CADRE = matiere("laque", "#E9E7E2")
M_PLAFOND = matiere("platre", "#F2F0EC")


def objet_boites(boites, nom, mat, genre, z=None):
    bm = bmesh.new()
    for b in boites:
        x0, y0, x1, y1, z0, z1 = b
        if z is not None:
            z0, z1 = z
        t = bmesh.new()
        bmesh.ops.create_cube(t, size=1.0)
        for v in t.verts:
            v.co = Vector((x0 if v.co.x < 0 else x1, y0 if v.co.y < 0 else y1, z0 if v.co.z < 0 else z1))
        me = bpy.data.meshes.new("tmp")
        t.to_mesh(me)
        t.free()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    me = bpy.data.meshes.new(nom)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(nom, me)
    COLL.objects.link(ob)
    ob.data.materials.append(mat)
    return ob


def union_soi(ob):
    """Union des pavés d'un même objet (booléen exact sur lui-même), puis faces coplanaires fusionnées."""
    vide = bpy.data.collections.new("vide_" + ob.name)
    mod = ob.modifiers.new("union", "BOOLEAN")
    mod.operation = "UNION"
    mod.solver = "EXACT"
    mod.operand_type = "COLLECTION"
    mod.collection = vide
    mod.use_self = True
    appliquer(ob)
    nettoyer(ob)


def appliquer(ob):
    bpy.context.view_layer.objects.active = ob
    for o in bpy.context.view_layer.objects:
        o.select_set(o == ob)
    for m in list(ob.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)


def nettoyer(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(1.0), verts=list(bm.verts), edges=list(bm.edges),
                             delimit={"MATERIAL"})
    bm.to_mesh(ob.data)
    bm.free()


def soustraire(ob, boites, nom):
    coupe = objet_boites(boites, nom, M_PLATRE, 0)
    mod = ob.modifiers.new("trous", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = coupe
    appliquer(ob)
    bpy.data.objects.remove(coupe, do_unlink=True)
    nettoyer(ob)


def ligne(seg):
    (u1, v1), (u2, v2) = seg
    horiz = abs(v1 - v2) < 1e-6
    if horiz:
        return True, v1, min(u1, u2), max(u1, u2)
    return False, u1, min(v1, v2), max(v1, v2)


def rect(horiz, c, a, b, d0, d1):
    """Rectangle au sol d'un objet le long d'un mur : de a à b sur le mur, de c + d0 à c + d1 en travers."""
    return (a, c + d0, b, c + d1) if horiz else (c + d0, a, c + d1, b)


journal("murs")
murs = objet_boites(S["murs"] + S["linteaux"], "murs", M_PLATRE, GENRE_MUR)
union_soi(murs)
# fenêtres : trous dans les murs, cadres, appuis
trous = []
for f in S["fenetres"]:
    horiz, c, a, b = ligne(f["segment"])
    x0, y0, x1, y1 = rect(horiz, c, a, b, -0.35, 0.35)
    allege = max(0.0, f.get("allege", 0.9))
    haut = min(H - 0.05, f.get("haut", 2.2))
    trous.append([x0, y0, x1, y1, allege if allege > 0 else -0.01, haut])
if trous:
    soustraire(murs, trous, "trous_fenetres")
# traits du plan bleu pour les murs : arêtes vives du maillage réuni
bmm = bmesh.new()
bmm.from_mesh(murs.data)
for e in bmm.edges:
    if len(e.link_faces) == 2 and e.calc_face_angle(0) > math.radians(30):
        TRAITS.append((tuple(e.verts[0].co), tuple(e.verts[1].co), TRAIT_MUR))
lg = bmm.faces.layers.int.new("genre")
lo = bmm.faces.layers.int.new("objet")
for fc in bmm.faces:
    fc[lg] = GENRE_MUR
bmm.to_mesh(murs.data)
bmm.free()

journal("sols et socle")
for p in S["pieces"]:
    mat = matiere("carrelage") if p["sol"] == "carrelage" else matiere("parquet", p.get("teinte") or "#CCCCCC")
    prisme(p["polygone"], p["triangles"], -0.012, 0.0, mat, objet=objet_index("piece:" + p["id"]))
# socle : sous les pièces et sous les murs, sombre, qui donne une épaisseur à la maquette
socle = objet_boites(S["murs"] + S["linteaux"], "socle", M_SOCLE, GENRE_SOCLE, z=(-0.16, -0.012))
bms = bmesh.new()
bms.from_mesh(socle.data)
for p in S["pieces"]:
    poly = p["polygone"]
    bas = [bms.verts.new((x, y, -0.16)) for x, y in poly]
    haut = [bms.verts.new((x, y, -0.012)) for x, y in poly]
    for a, b, c in p["triangles"]:
        bms.faces.new((haut[a], haut[b], haut[c]))
        bms.faces.new((bas[c], bas[b], bas[a]))
    n = len(poly)
    for i in range(n):
        j = (i + 1) % n
        bms.faces.new((bas[i], bas[j], haut[j], haut[i]))
bmesh.ops.recalc_face_normals(bms, faces=list(bms.faces))
bms.to_mesh(socle.data)
bms.free()
union_soi(socle)
bmx = bmesh.new()
bmx.from_mesh(socle.data)
lg = bmx.faces.layers.int.new("genre")
bmx.faces.layers.int.new("objet")
for fc in bmx.faces:
    fc[lg] = GENRE_SOCLE
bmx.to_mesh(socle.data)
bmx.free()
# plafond : même emprise que le socle, au-dessus des murs, pour le rebond de la lumière (jamais exporté)
dehors = [p for p in S["pieces"] if p["type"] == "exterieur"]
if dehors:
    # terrasse à ciel ouvert : plafond au-dessus des seules pièces intérieures et des murs pleins
    plafond = objet_boites([b for b in S["murs"] + S["linteaux"] if b[5] >= H - 0.01], "plafond", M_PLAFOND, 0,
                           z=(H + 0.0005, H + 0.15))
    bmc = bmesh.new()
    bmc.from_mesh(plafond.data)
    for p in S["pieces"]:
        if p in dehors:
            continue
        for z in (H + 0.0005, H + 0.15):
            v = [bmc.verts.new((x, y, z)) for x, y in p["polygone"]]
            for a, b, c in p["triangles"]:
                bmc.faces.new((v[a], v[b], v[c]))
    bmc.to_mesh(plafond.data)
    bmc.free()
else:
    plafond = socle.copy()
    plafond.data = socle.data.copy()
    plafond.name = "plafond"
    COLL.objects.link(plafond)
    plafond.location.z = H + 0.16 - 0.012 + 0.0005
plafond.data.materials.clear()
plafond.data.materials.append(M_PLAFOND)

# seuils des portes et chambranles
debut_cadres = len(MORCEAUX)
TRAIT_COURANT[0] = TRAIT_MUR
for o in S["ouvertures"]:
    horiz, c, a, b = ligne(o["segment"])
    if o.get("porte"):
        x0, y0, x1, y1 = rect(horiz, c, a, b, -0.07, 0.07)
        boite(x0, y0, x1, y1, -0.012, 0.004, M_SEUIL, biseau=0.002, trait=False)
        haut = S["linteau"]
        for u0, u1 in ((a - 0.06, a), (b, b + 0.06)):
            x0, y0, x1, y1 = rect(horiz, c, u0, u1, -0.085, 0.085)
            boite(x0, y0, x1, y1, 0.0, haut + 0.06, M_CADRE, biseau=0.004)
        x0, y0, x1, y1 = rect(horiz, c, a - 0.06, b + 0.06, -0.085, 0.085)
        boite(x0, y0, x1, y1, haut, haut + 0.06, M_CADRE, biseau=0.004)
for f in S["fenetres"]:
    horiz, c, a, b = ligne(f["segment"])
    allege = max(0.0, f.get("allege", 0.9))
    haut = min(H - 0.05, f.get("haut", 2.2))
    # cadre dormant dans l'épaisseur du mur (côté extérieur), montant central, appui intérieur
    ext = -1.0
    for u0, u1 in ((a, a + 0.05), (b - 0.05, b), ((a + b) / 2 - 0.025, (a + b) / 2 + 0.025)):
        x0, y0, x1, y1 = rect(horiz, c, u0, u1, ext * EP * 0.75, ext * EP * 0.25)
        boite(x0, y0, x1, y1, allege, haut, M_CADRE, biseau=0.003)
    for z0, z1 in ((allege, allege + 0.05), (haut - 0.05, haut)):
        x0, y0, x1, y1 = rect(horiz, c, a, b, ext * EP * 0.75, ext * EP * 0.25)
        boite(x0, y0, x1, y1, z0, z1, M_CADRE, biseau=0.003)
    if allege > 0.05:
        x0, y0, x1, y1 = rect(horiz, c, a - 0.04, b + 0.04, -0.03, 0.04)
        boite(x0, y0, x1, y1, allege - 0.03, allege, M_SEUIL, biseau=0.004)
en_mur(debut_cadres)
TRAIT_COURANT[0] = TRAIT_MEUBLE
# plinthes
for p in S["plinthes"]:
    boite(*p, M_PLINTHE, biseau=0.003, trait=False)

# ---------------------------------------------------------------- meubles


def piece_de(nom):
    for p in S["pieces"]:
        if p["id"] == nom:
            return p
    return None


def piece_contenant(x, y):
    for p in S["pieces"]:
        poly, dedans = p["polygone"], False
        for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                dedans = not dedans
        if dedans:
            return p
    return None


def dans_piece(x, y):
    return piece_contenant(x, y) is not None


def face_avant(m):
    """Côté du meuble tourné vers la pièce : l'opposé du côté le plus proche d'un mur de sa pièce."""
    x0, y0, x1, y1 = m["boite"][:4]
    p = piece_de(m.get("piece"))
    if not p:
        return "-y"
    poly = p["polygone"]
    dist = {"-x": 9, "+x": 9, "-y": 9, "+y": 9}
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if abs(ax - bx) < 1e-6 and min(ay, by) < y1 and max(ay, by) > y0:
            dist["-x"] = min(dist["-x"], abs(x0 - ax)) if ax <= x0 + 0.05 else dist["-x"]
            dist["+x"] = min(dist["+x"], abs(ax - x1)) if ax >= x1 - 0.05 else dist["+x"]
        if abs(ay - by) < 1e-6 and min(ax, bx) < x1 and max(ax, bx) > x0:
            dist["-y"] = min(dist["-y"], abs(y0 - ay)) if ay <= y0 + 0.05 else dist["-y"]
            dist["+y"] = min(dist["+y"], abs(ay - y1)) if ay >= y1 - 0.05 else dist["+y"]
    dos = min(dist, key=dist.get)
    return {"-x": "+x", "+x": "-x", "-y": "+y", "+y": "-y"}[dos]


def facades(x0, y0, x1, y1, z0, z1, avant, n, mat, objet, saillie=0.012, jeu=0.004):
    """n panneaux de façade (portes ou tiroirs côte à côte) sur le côté avant, séparés d'un joint."""
    if avant in ("-y", "+y"):
        y = y0 if avant == "-y" else y1
        s = -saillie if avant == "-y" else saillie
        w = (x1 - x0) / n
        for i in range(n):
            boite(x0 + i * w + jeu, y, x0 + (i + 1) * w - jeu, y + s, z0 + jeu, z1 - jeu, mat, objet=objet,
                  biseau=0.003, trait=False)
    else:
        x = x0 if avant == "-x" else x1
        s = -saillie if avant == "-x" else saillie
        w = (y1 - y0) / n
        for i in range(n):
            boite(x, y0 + i * w + jeu, x + s, y0 + (i + 1) * w - jeu, z0 + jeu, z1 - jeu, mat, objet=objet,
                  biseau=0.003, trait=False)


def tiroirs(x0, y0, x1, y1, z0, z1, avant, n, mat, objet):
    h = (z1 - z0) / n
    for i in range(n):
        facades(x0, y0, x1, y1, z0 + i * h, z0 + (i + 1) * h, avant, 1, mat, objet)


M_PIED = matiere("metal", "#2B2B2D")
M_PLAN = matiere("pierre", "#E6E1D8")
M_MATELAS = matiere("linge", "#F1EFEA")
M_COUETTE = matiere("linge", "#E9E4DA")
M_OREILLER = matiere("linge", "#F7F5F0")


def meuble(m):
    x0, y0, x1, y1, z0, z1 = m["boite"]
    o = objet_index("meuble:" + m["id"])
    mat = matiere(m["matiere"], m["couleur"])
    forme = m["forme"]
    lx, ly, hz = x1 - x0, y1 - y0, z1 - z0
    av = face_avant(m)
    if forme == "canape":
        if z0 > 0.2:      # dossier : un long coussin rond
            boite(x0, y0, x1, y1, z0 - 0.02, z1, mat, objet=o, biseau=0.07, segments=4)
        else:             # assise : socle et coussins bombés
            boite(x0, y0, x1, y1, z0 + 0.06, z1 - 0.12, mat, objet=o, biseau=0.03, segments=3)
            long_x = lx >= ly
            n = max(1, round((lx if long_x else ly) / 0.8))
            for i in range(n):
                if long_x:
                    a, b = x0 + i * lx / n, x0 + (i + 1) * lx / n
                    boite(a + 0.008, y0 + 0.01, b - 0.008, y1 - 0.01, z1 - 0.13, z1, mat, objet=o, biseau=0.06,
                          segments=4)
                else:
                    a, b = y0 + i * ly / n, y0 + (i + 1) * ly / n
                    boite(x0 + 0.01, a + 0.008, x1 - 0.01, b - 0.008, z1 - 0.13, z1, mat, objet=o, biseau=0.06,
                          segments=4)
            for (a, b, c, d) in ((x0 + 0.04, y0 + 0.04, x0 + 0.08, y0 + 0.08), (x1 - 0.08, y0 + 0.04, x1 - 0.04, y0 + 0.08),
                                 (x0 + 0.04, y1 - 0.08, x0 + 0.08, y1 - 0.04), (x1 - 0.08, y1 - 0.08, x1 - 0.04, y1 - 0.04)):
                boite(a, b, c, d, 0.0, z0 + 0.06, M_PIED, objet=o, biseau=0.005, trait=False)
    elif forme == "lit":
        # tête de lit du côté du chevet le plus proche, sinon du côté du mur
        tete = {"+y": "-y", "-y": "+y", "+x": "-x", "-x": "+x"}[av] if False else None
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        chevets = [c for c in S["meubles"] if c["forme"] == "caisson" and c.get("piece") == m.get("piece")]
        if chevets:
            c = min(chevets, key=lambda c: math.hypot((c["boite"][0] + c["boite"][2]) / 2 - cx,
                                                       (c["boite"][1] + c["boite"][3]) / 2 - cy))
            ccx, ccy = (c["boite"][0] + c["boite"][2]) / 2, (c["boite"][1] + c["boite"][3]) / 2
            if lx < ly:
                tete = "+y" if ccy > cy else "-y"
            else:
                tete = "+x" if ccx > cx else "-x"
        else:
            tete = "+y" if lx < ly else "+x"
        boite(x0, y0, x1, y1, 0.08, 0.3, mat, objet=o, biseau=0.01)
        boite(x0 + 0.03, y0 + 0.03, x1 - 0.03, y1 - 0.03, 0.3, z1 - 0.04, M_MATELAS, objet=o, biseau=0.04, segments=3)
        for (a, b, c, d) in ((x0 + 0.05, y0 + 0.05, x0 + 0.1, y0 + 0.1), (x1 - 0.1, y0 + 0.05, x1 - 0.05, y0 + 0.1),
                             (x0 + 0.05, y1 - 0.1, x0 + 0.1, y1 - 0.05), (x1 - 0.1, y1 - 0.1, x1 - 0.05, y1 - 0.05)):
            boite(a, b, c, d, 0.0, 0.08, M_PIED, objet=o, biseau=0.004, trait=False)
        # couette sur les deux tiers côté pieds, oreillers côté tête, tête de lit
        if tete in ("+y", "-y"):
            s = 1 if tete == "+y" else -1
            yt = y1 if s > 0 else y0
            yc = yt - s * 0.62 * ly
            boite(x0 + 0.01, min(yc, yt - s * ly), x1 - 0.01, max(yc, yt - s * ly), z1 - 0.06, z1 + 0.02, M_COUETTE,
                  objet=o, biseau=0.045, segments=4)
            nb = 2 if lx > 1.1 else 1
            w = (lx - 0.12) / nb
            for i in range(nb):
                a = x0 + 0.06 + i * w
                boite(a + 0.02, yt - s * 0.48, a + w - 0.02, yt - s * 0.1, z1 - 0.04, z1 + 0.1, M_OREILLER, objet=o,
                      biseau=0.05, segments=4)
            boite(x0 - 0.02, yt, x1 + 0.02, yt + s * 0.06, 0.0, z1 + 0.45, mat, objet=o, biseau=0.015, segments=2)
        else:
            s = 1 if tete == "+x" else -1
            xt = x1 if s > 0 else x0
            xc = xt - s * 0.62 * lx
            boite(min(xc, xt - s * lx), y0 + 0.01, max(xc, xt - s * lx), y1 - 0.01, z1 - 0.06, z1 + 0.02, M_COUETTE,
                  objet=o, biseau=0.045, segments=4)
            nb = 2 if ly > 1.1 else 1
            w = (ly - 0.12) / nb
            for i in range(nb):
                a = y0 + 0.06 + i * w
                boite(xt - s * 0.48, a + 0.02, xt - s * 0.1, a + w - 0.02, z1 - 0.04, z1 + 0.1, M_OREILLER, objet=o,
                      biseau=0.05, segments=4)
            boite(xt, y0 - 0.02, xt + s * 0.06, y1 + 0.02, 0.0, z1 + 0.45, mat, objet=o, biseau=0.015, segments=2)
    elif forme == "lits_superposes":
        for (a, b) in ((x0, y0), (x1 - 0.05, y0), (x0, y1 - 0.05), (x1 - 0.05, y1 - 0.05)):
            boite(a, b, a + 0.05, b + 0.05, 0.0, z1, mat, objet=o, biseau=0.006)
        for zb in (0.18, 1.12):
            boite(x0 + 0.05, y0 + 0.01, x1 - 0.05, y1 - 0.01, zb, zb + 0.05, mat, objet=o, biseau=0.006)
            boite(x0 + 0.06, y0 + 0.04, x1 - 0.06, y1 - 0.04, zb + 0.05, zb + 0.2, M_MATELAS, objet=o, biseau=0.035,
                  segments=3)
            boite(x0 + 0.06, y0 + 0.3, x1 - 0.06, y1 - 0.04, zb + 0.17, zb + 0.24, M_COUETTE, objet=o, biseau=0.03,
                  segments=3)
        boite(x0 + 0.05, y0 + 0.01, x1 - 0.05, y0 + 0.04, 1.37, 1.55, mat, objet=o, biseau=0.006)
        boite(x0 + 0.05, y1 - 0.04, x1 - 0.05, y1 - 0.01, 1.37, 1.55, mat, objet=o, biseau=0.006)
    elif forme == "table":
        boite(x0, y0, x1, y1, z1 - 0.035, z1, mat, objet=o, biseau=0.006)
        e = 0.05
        for (a, b) in ((x0 + e, y0 + e), (x1 - e - 0.045, y0 + e), (x0 + e, y1 - e - 0.045), (x1 - e - 0.045, y1 - e - 0.045)):
            boite(a, b, a + 0.045, b + 0.045, 0.0, z1 - 0.035, mat if m["matiere"].startswith("bois") else M_PIED,
                  objet=o, biseau=0.004)
    elif forme == "cuisine":
        boite(x0 + 0.05, y0 + 0.05, x1 - 0.05, y1 - 0.05, 0.0, 0.1, M_SOCLE, objet=o, biseau=0.002, trait=False)
        boite(x0 + 0.02, y0 + 0.02, x1 - 0.02, y1 - 0.02, 0.1, z1 - 0.04, mat, objet=o, biseau=0.003)
        boite(x0, y0, x1, y1, z1 - 0.04, z1, matiere("bois_clair", m["couleur_plan"]) if m.get("couleur_plan") else M_PLAN,
              objet=o, biseau=0.004)
        n = max(1, round(max(lx, ly) / 0.6))
        long_x = lx >= ly
        cotes = ("-y", "+y") if long_x else ("-x", "+x")
        for cote in cotes:
            if cote != av and (lx > 0.75 and ly > 0.75) is False and m["id"].find("ilot") < 0:
                continue
            facades(x0 + 0.02, y0 + 0.02, x1 - 0.02, y1 - 0.02, 0.1, z1 - 0.045, cote, n, mat, o)
    elif forme == "frigo":
        boite(x0, y0, x1, y1, 0.0, z1, mat, objet=o, biseau=0.012)
        facades(x0, y0, x1, y1, 0.02, z1 * 0.62, av, 1, mat, o, saillie=0.01, jeu=0.006)
        facades(x0, y0, x1, y1, z1 * 0.62, z1 - 0.02, av, 1, mat, o, saillie=0.01, jeu=0.006)
    elif forme == "hublot":    # lave-linge ou sèche-linge : bandeau de commande, hublot cerclé, vitre sombre
        boite(x0, y0, x1, y1, z0, z1, mat, objet=o, biseau=0.012)
        facades(x0, y0, x1, y1, z1 - 0.13, z1 - 0.015, av, 1, matiere("laque", "#C9CDD1"), o, saillie=0.006, jeu=0.012)
        cx, cy, cz = (x0 + x1) / 2, (y0 + y1) / 2, z0 + (hz - 0.13) * 0.52
        px, py = {"-x": (x0, cy), "+x": (x1, cy), "-y": (cx, y0), "+y": (cx, y1)}[av]
        r = 0.36 * min(hz - 0.13, lx if av[1] == "y" else ly)
        disque(px, py, cz, av, r, 0.03, matiere("metal", "#9AA0A6"), objet=o)
        disque(px, py, cz, av, r * 0.76, 0.036, matiere("ecran", "#16191D"), objet=o)
    elif forme == "caisson_pieds":
        boite(x0, y0, x1, y1, 0.12, z1, mat, objet=o, biseau=0.006)
        for (a, b) in ((x0 + 0.05, y0 + 0.05), (x1 - 0.08, y0 + 0.05), (x0 + 0.05, y1 - 0.08), (x1 - 0.08, y1 - 0.08)):
            boite(a, b, a + 0.03, b + 0.03, 0.0, 0.12, M_PIED, objet=o, biseau=0.004, trait=False)
        facades(x0, y0, x1, y1, 0.13, z1 - 0.01, av, max(2, round(max(lx, ly) / 0.45)), mat, o, saillie=0.006)
    elif forme in ("caisson", "commode"):
        boite(x0, y0, x1, y1, 0.0, z1 - 0.03, mat, objet=o, biseau=0.004)
        boite(x0 - 0.01, y0 - 0.01, x1 + 0.01, y1 + 0.01, z1 - 0.03, z1, mat, objet=o, biseau=0.005)
        tiroirs(x0, y0, x1, y1, 0.04, z1 - 0.035, av, 3 if forme == "commode" else 2, mat, o)
    elif forme == "armoire":
        boite(x0, y0, x1, y1, 0.0, z1, mat, objet=o, biseau=0.006)
        facades(x0, y0, x1, y1, 0.06, z1 - 0.03, av, max(2, round(max(lx, ly) / 0.5)), mat, o, saillie=0.01)
    elif forme == "tele":
        # dalle fine au milieu de l'épaisseur donnée, écran sur le côté avant, petits pieds
        if lx >= ly:
            cy = (y0 + y1) / 2
            boite(x0, cy - 0.02, x1, cy + 0.02, z0 + 0.03, z1, mat, objet=o, biseau=0.004)
            s = -1 if av == "-y" else 1
            boite(x0 + 0.012, cy + s * 0.02, x1 - 0.012, cy + s * 0.022, z0 + 0.042, z1 - 0.012,
                  matiere("ecran", "#050506"), genre=GENRE_ECRAN, objet=o, biseau=0.0, trait=False)
            for a in (x0 + 0.15, x1 - 0.19):
                boite(a, cy - 0.06, a + 0.04, cy + 0.06, z0, z0 + 0.03, M_PIED, objet=o, biseau=0.004, trait=False)
        else:
            cx = (x0 + x1) / 2
            boite(cx - 0.02, y0, cx + 0.02, y1, z0 + 0.03, z1, mat, objet=o, biseau=0.004)
            s = -1 if av == "-x" else 1
            boite(cx + s * 0.02, y0 + 0.012, cx + s * 0.022, y1 - 0.012, z0 + 0.042, z1 - 0.012,
                  matiere("ecran", "#050506"), genre=GENRE_ECRAN, objet=o, biseau=0.0, trait=False)
    elif forme == "enceinte":
        boite(x0, y0, x1, y1, z0, z1, mat, objet=o, biseau=min(0.02, 0.3 * min(lx, ly, hz)), segments=3)
    elif forme == "lavabo":
        boite(x0 + 0.02, y0, x1 - 0.02, y1, 0.12, z1 - 0.05, matiere("bois", "#8E7458"), objet=o, biseau=0.004)
        boite(x0, y0, x1, y1, z1 - 0.05, z1, matiere("ceramique", m["couleur"]), objet=o, biseau=0.012, segments=3)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        boite(cx - lx * 0.3, cy - ly * 0.25, cx + lx * 0.3, cy + ly * 0.25, z1 - 0.004, z1 + 0.001,
              matiere("ceramique", "#C9CED2"), objet=o, biseau=0.0, trait=False)
    elif forme == "etagere":   # étagère ouverte : montants, tablettes et quelques objets posés
        for (a, b) in ((x0, y0), (x1 - 0.03, y0), (x0, y1 - 0.03), (x1 - 0.03, y1 - 0.03)):
            boite(a, b, a + 0.03, b + 0.03, z0, z1, M_PIED if m["couleur"] < "#8" else mat, objet=o, biseau=0.003)
        rng = random.Random(m["id"])
        n = max(2, round(hz / 0.4))
        for i in range(n + 1):
            z = z0 + 0.06 + i * (hz - 0.09) / n
            boite(x0, y0, x1, y1, z, z + 0.025, matiere("bois", "#A58A68") if m["couleur"] < "#8" else mat, objet=o,
                  biseau=0.003, trait=False)
            u, long_x = 0.06, lx >= ly
            while i < n and u < max(lx, ly) - 0.2:
                w, h = rng.uniform(0.08, 0.2), rng.uniform(0.1, 0.26)
                c = matiere("mat", rng.choice(("#7C8A6A", "#B9A88C", "#5C5F66", "#C7653F", "#E2DED4")))
                r = (x0 + u, y0 + 0.05, x0 + u + w, y1 - 0.05) if long_x else (x0 + 0.05, y0 + u, x1 - 0.05, y0 + u + w)
                if rng.random() < 0.7:
                    boite(*r, z + 0.025, z + 0.025 + h, c, objet=o, biseau=0.01, trait=False)
                u += w + rng.uniform(0.03, 0.12)
    elif forme == "baignoire":
        r = 0.07
        for q in ((x0, y0, x1, y0 + r), (x0, y1 - r, x1, y1), (x0, y0 + r, x0 + r, y1 - r), (x1 - r, y0 + r, x1, y1 - r)):
            boite(*q, 0.0, z1, mat, objet=o, biseau=0.012, segments=3)
        boite(x0 + r, y0 + r, x1 - r, y1 - r, 0.0, z1 - 0.36, matiere("ceramique", "#E3E6E8"), objet=o, biseau=0.01)
    elif forme == "wc":        # réservoir contre le mur, cuvette devant
        dx, dy = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}[av]
        e = 0.18
        res = (x0 if dx >= 0 else x1 - e, y0 if dy >= 0 else y1 - e, x1 if dx <= 0 else x0 + e, y1 if dy <= 0 else y0 + e)
        boite(*res, 0.0, z1, mat, objet=o, biseau=0.02, segments=3)
        cuv = (x0 + (e if dx > 0 else 0), y0 + (e if dy > 0 else 0), x1 - (e if dx < 0 else 0), y1 - (e if dy < 0 else 0))
        boite(*cuv, 0.0, 0.42, mat, objet=o, biseau=0.08, segments=4)
        boite(cuv[0] + 0.06, cuv[1] + 0.06, cuv[2] - 0.06, cuv[3] - 0.06, 0.42, 0.435, matiere("ceramique", "#D5DADD"),
              objet=o, biseau=0.004, trait=False)
    elif forme == "receveur":
        boite(x0, y0, x1, y1, 0.0, max(z1, 0.05), matiere("ceramique", m["couleur"]), objet=o, biseau=0.01, segments=3)
    else:
        boite(x0, y0, x1, y1, z0, z1, mat, objet=o, biseau=0.008)


journal("meubles")
for m in S["meubles"]:
    debut = len(MORCEAUX)
    meuble(m)
    if m["boite"][5] >= H - 0.05:    # meuble jusqu'au plafond (pilier, colonne) : coupé avec les murs
        en_mur(debut)

# ---------------------------------------------------------------- habillage : tapis, chaises, plantes
# Rien n'est relevé ici : tout se déduit des meubles et des fenêtres (tapis sous le canapé, la table et les lits,
# chaises autour de la table, une plante à côté des fenêtres des pièces de vie). C'est ce qui donne de la densité
# à la maquette, comme une maison meublée et non un plan.
M_TAPIS = [matiere("tapis", c) for c in ("#8C7A66", "#6F5E52", "#A39484", "#5E6670")]
M_CHAISE = matiere("bois", "#6B4A33")
M_ASSISE = matiere("tissu", "#CFC6B8")
M_POT = matiere("ceramique", "#D9D2C7")
M_TERRE = matiere("mat", "#3A2A1E")
M_FEUILLE = [matiere("feuille", c) for c in ("#3E6B3A", "#4F7D45", "#335C34")]


def bornes_piece(p):
    xs, ys = [q[0] for q in p["polygone"]], [q[1] for q in p["polygone"]]
    return min(xs), min(ys), max(xs), max(ys)


def libre(x0, y0, x1, y1, sauf=None, piece=None):
    """Rectangle au sol sans meuble (sauf celui donné) et dans la pièce."""
    for m in S["meubles"]:
        if m is sauf:
            continue
        a, b, c, d = m["boite"][:4]
        if x0 < c and x1 > a and y0 < d and y1 > b:
            return False
    return piece is None or all((piece_contenant(x, y) or {}).get("id") == piece
                                for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)))


def tapis(x0, y0, x1, y1, piece, k, m=None):
    if m and m.get("tapis") is False:
        return
    p = piece_de(piece)
    if p:
        bx0, by0, bx1, by1 = bornes_piece(p)
        x0, y0, x1, y1 = max(x0, bx0 + 0.12), max(y0, by0 + 0.12), min(x1, bx1 - 0.12), min(y1, by1 - 0.12)
    if x1 - x0 > 0.6 and y1 - y0 > 0.6:
        boite(x0, y0, x1, y1, 0.0, 0.012, matiere("tapis", m["couleur_tapis"]) if m and m.get("couleur_tapis") else M_TAPIS[k % len(M_TAPIS)],
              objet=objet_index("tapis"), biseau=0.004,
              trait=False)


def chaise(cx, cy, dos, o):
    """Chaise de 42 cm, dossier du côté « dos » (+x, -x, +y, -y)."""
    c = 0.21
    x0, y0, x1, y1 = cx - c, cy - c, cx + c, cy + c
    for a, b in ((x0 + 0.02, y0 + 0.02), (x1 - 0.05, y0 + 0.02), (x0 + 0.02, y1 - 0.05), (x1 - 0.05, y1 - 0.05)):
        boite(a, b, a + 0.03, b + 0.03, 0.0, 0.44, M_CHAISE, objet=o, biseau=0.004, trait=False)
    boite(x0, y0, x1, y1, 0.42, 0.47, M_ASSISE, objet=o, biseau=0.015, segments=3)
    e = 0.035
    r = {"+x": (x1 - e, y0, x1, y1), "-x": (x0, y0, x0 + e, y1), "+y": (x0, y1 - e, x1, y1), "-y": (x0, y0, x1, y0 + e)}[dos]
    boite(*r, 0.47, 0.86, M_CHAISE, objet=o, biseau=0.008)


def plante(cx, cy, o, graine):
    rng = random.Random(graine)
    cylindre(cx, cy, 0.0, 0.32, 0.12, 0.15, M_POT, objet=o, segments=20)
    cylindre(cx, cy, 0.30, 0.31, 0.135, 0.135, M_TERRE, objet=o, segments=20)
    for i in range(9):
        bm = bmesh.new()
        r = rng.uniform(0.1, 0.17)
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=r)
        ang, d = rng.uniform(0, 2 * math.pi), rng.uniform(0.0, 0.14)
        h = rng.uniform(0.5, 1.15)
        for v in bm.verts:
            v.co.z *= 0.75
            v.co += Vector((cx + d * math.cos(ang), cy + d * math.sin(ang), h))
        MORCEAUX.append((bm, M_FEUILLE[i % len(M_FEUILLE)], GENRE_SURFACE, o))
    cylindre(cx, cy, 0.3, 0.75, 0.012, 0.008, M_TERRE, objet=o, segments=6)


journal("habillage")
k_tapis = 0
for m in S["meubles"]:
    x0, y0, x1, y1, z0, z1 = m["boite"]
    if m["forme"] == "canape" and z0 < 0.2 and (x1 - x0) * (y1 - y0) > 1.0:
        av = face_avant(m)
        # face avant du canapé : à l'opposé de son dossier quand il en a un
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        for d in S["meubles"]:
            a, b, c2, d2, dz0, _ = d["boite"]
            if d["forme"] == "canape" and dz0 > 0.2 and a < x1 and c2 > x0 and b < y1 and d2 > y0:
                dx, dy = (a + c2) / 2 - cx, (b + d2) / 2 - cy
                av = ("-x" if dx > 0 else "+x") if abs(dx) > abs(dy) else ("-y" if dy > 0 else "+y")
        long_x = av in ("+y", "-y")          # le canapé s'étend le long de x si sa face avant regarde en y
        r = [x0 + 0.25, y0, x1 - 0.25, y1] if long_x else [x0, y0 + 0.25, x1, y1 - 0.25]
        if av == "+y":
            r[1], r[3] = y1 - 0.3, y1 + 1.5
        elif av == "-y":
            r[1], r[3] = y0 - 1.5, y0 + 0.3
        elif av == "+x":
            r[0], r[2] = x1 - 0.3, x1 + 1.5
        else:
            r[0], r[2] = x0 - 1.5, x0 + 0.3
        tapis(*r, m.get("piece"), k_tapis, m)
        k_tapis += 1
    elif m["forme"] == "table" and m.get("chaises") is not False:
        o = objet_index("chaises:" + m["id"])
        long_x = (x1 - x0) >= (y1 - y0)
        L = (x1 - x0) if long_x else (y1 - y0)
        n = max(1, int(L / 0.6))
        if L > 2.2 * min(x1 - x0, y1 - y0):
            # plan long et étroit : un bureau, une seule chaise devant, au milieu
            av = face_avant(m)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            pos = {"+x": (x1 + 0.12, cy), "-x": (x0 - 0.12, cy), "+y": (cx, y1 + 0.12), "-y": (cx, y0 - 0.12)}[av]
            chaise(*pos, av, o)
            continue
        tapis(x0 - 0.6, y0 - 0.6, x1 + 0.6, y1 + 0.6, m.get("piece"), k_tapis, m)
        k_tapis += 1
        for i in range(n):
            u = (x0 if long_x else y0) + (i + 0.5) * L / n
            for cote in (-1, 1):
                if long_x:
                    cy = (y0 - 0.12) if cote < 0 else (y1 + 0.12)
                    if libre(u - 0.21, cy - 0.21, u + 0.21, cy + 0.21, sauf=m, piece=m.get("piece")):
                        chaise(u, cy, "-y" if cote < 0 else "+y", o)
                else:
                    cx = (x0 - 0.12) if cote < 0 else (x1 + 0.12)
                    if libre(cx - 0.21, u - 0.21, cx + 0.21, u + 0.21, sauf=m, piece=m.get("piece")):
                        chaise(cx, u, "-x" if cote < 0 else "+x", o)
    elif m["forme"] == "lit":
        tapis(x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5, m.get("piece"), k_tapis, m)
        k_tapis += 1

for i, f in enumerate(S["fenetres"]):
    horiz, c, a, b = ligne(f["segment"])
    pt = (lambda u, v: (u, c + v)) if horiz else (lambda u, v: (c + v, u))
    for u, v in ((a - 0.3, 0.3), (b + 0.3, 0.3), (a - 0.3, -0.3), (b + 0.3, -0.3)):
        x, y = pt(u, v)
        p = piece_contenant(x, y)
        if p and p.get("type") in ("sejour", "chambre") and libre(x - 0.2, y - 0.2, x + 0.2, y + 0.2, piece=p["id"]):
            plante(x, y, objet_index("plante:" + f["id"]), i)
            break

# ---------------------------------------------------------------- luminaires et lampes

LAMPES = []          # (entité, objet lumière Blender)
M_SUSP = matiere("metal", "#1F1F21")
M_ABAT = matiere("abat_jour", "#EDE4D3")
M_DIFFUSEUR = matiere("abat_jour", "#F4F1EA")


def support_sous(x, y, z):
    haut = 0.0
    for m in S["meubles"]:
        x0, y0, x1, y1, z0, z1 = m["boite"]
        if x0 <= x <= x1 and y0 <= y <= y1 and z1 <= z + 0.05:
            haut = max(haut, z1)
    return haut


for i, l in enumerate(S["lampes"]):
    x, y, z = l["xyz"]
    o = objet_index("lampe:" + l["entite"])
    g = GENRE_LAMPE + i
    t = l["type"]
    if t == "suspension":
        # câble jusqu'au plafond pour la lumière, mais seuls ses 35 premiers centimètres restent à l'écran
        cylindre(x, y, z + 0.1, z + 0.45, 0.004, 0.004, M_SUSP, objet=o, segments=8)
        d = len(MORCEAUX)
        cylindre(x, y, z + 0.45, H, 0.004, 0.004, M_SUSP, objet=o, segments=8)
        en_mur(d)
        cylindre(x, y, z - 0.08, z + 0.12, 0.17, 0.05, M_SUSP, objet=o, segments=32, ouvert=True, epaisseur=0.004)
        # face intérieure du chapeau : elle s'illumine avec la lampe
        cylindre(x, y, z - 0.075, z + 0.115, 0.165, 0.047, M_DIFFUSEUR, genre=g, objet=o, segments=32, ouvert=True)
        rayon, zl = 0.03, z
    elif t == "plafonnier":
        cylindre(x, y, H - 0.07, H, 0.2, 0.2, M_DIFFUSEUR, genre=g, objet=o, segments=40)
        rayon, zl = 0.08, H - 0.12
    else:   # lampe à poser
        base = support_sous(x, y, z)
        cylindre(x, y, base, base + 0.025, 0.065, 0.065, M_SUSP, objet=o, segments=24)
        cylindre(x, y, base + 0.025, z - 0.02, 0.008, 0.008, M_SUSP, objet=o, segments=8)
        cylindre(x, y, z - 0.08, z + 0.13, 0.14, 0.1, M_ABAT, genre=g, objet=o, segments=32, ouvert=True,
                 epaisseur=0.003)
        rayon, zl = 0.025, z
    lum = bpy.data.lights.new(l["entite"], "POINT")
    lum.energy = 40.0
    lum.shadow_soft_size = rayon
    lum.color = (1, 1, 1)
    lo = bpy.data.objects.new("lum_" + l["entite"], lum)
    lo.location = (x, y, zl)
    COLL.objects.link(lo)
    LAMPES.append((l["entite"], lo))
    TRAITS.append(((x - 0.12, y, z), (x + 0.12, y, z), TRAIT_LAMPE))
    TRAITS.append(((x, y - 0.12, z), (x, y + 0.12, z), TRAIT_LAMPE))

# ---------------------------------------------------------------- réunion en un maillage

journal(f"réunion de {len(MORCEAUX)} morceaux")
objs = [murs, socle]
for k, (bm, mat, genre, objet) in enumerate(MORCEAUX):
    objs.append(vers_objet(bm, f"m{k}", mat, genre, objet))
for o in bpy.context.view_layer.objects:
    o.select_set(o in objs)
bpy.context.view_layer.objects.active = murs
bpy.ops.object.join()
maison = murs
maison.name = "maison"
# La caméra reste toujours au-dessus du sol : les faces tournées vers le bas ne sont jamais vues, elles quittent le
# maillage (les meubles bloquent encore la lumière par leurs autres faces). Le haut des murs est séparé du bas
# à COUPE_HAUT, pour lui donner moins de place dans l'atlas (la page coupe les murs plus bas en général).
COUPE_HAUT = 1.5
bm = bmesh.new()
bm.from_mesh(maison.data)
lg = bm.faces.layers.int["genre"]
bm.faces.ensure_lookup_table()
# le dessus du socle est caché sous les sols et les murs : seuls ses flancs se voient
bas = [f for f in bm.faces if f.normal.z < -0.7 or (f[lg] == GENRE_SOCLE and f.normal.z > 0.7)]
bmesh.ops.delete(bm, geom=bas, context="FACES")


# arcs de débattement des portes, au sol, comme sur un plan d'architecte, du côté d'une pièce
for o in S["ouvertures"]:
    if not o.get("porte"):
        continue
    horiz, c, a, b = ligne(o["segment"])
    r = b - a
    pt = (lambda u, v: (u, c + v)) if horiz else (lambda u, v: (c + v, u))
    cote = next((sg for sg in (1, -1) if dans_piece(*pt(a + r / 2, sg * r * 0.5))), 1)
    arc = [pt(a + r * math.cos(t), cote * r * math.sin(t)) for t in np.linspace(0, math.pi / 2, 13)]
    for (x0, y0), (x1, y1) in zip(arc, arc[1:]):
        TRAITS.append(((x0, y0, 0.006), (x1, y1, 0.006), TRAIT_PORTE))
    TRAITS.append(((*pt(a, 0), 0.006), (*pt(a, cote * r), 0.006), TRAIT_PORTE))


# faces de mur tournées vers l'extérieur : la page les éclaire moins (le ciel de nuit les rendait bleu clair)
nb_facade = 0
for f in bm.faces:
    if f[lg] == GENRE_MUR and abs(f.normal.z) < 0.5:
        c = f.calc_center_median() + f.normal * 0.06
        if not dans_piece(c.x, c.y):
            f[lg] = GENRE_FACADE
            nb_facade += 1
faces_murs = [f for f in bm.faces if f[lg] in (GENRE_MUR, GENRE_FACADE)]
geom = list({v for f in faces_murs for v in f.verts}) + list({e for f in faces_murs for e in f.edges}) + faces_murs
res = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, COUPE_HAUT), plane_no=(0, 0, 1))
coupe = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
bmesh.ops.split_edges(bm, edges=coupe)
bm.to_mesh(maison.data)
bm.free()
nb_tris = sum(len(p.vertices) - 2 for p in maison.data.polygons)
journal(f"maison : {len(maison.data.polygons)} faces, {nb_tris} triangles")

# ---------------------------------------------------------------- atlas UV (une seule carte)

bpy.ops.object.select_all(action="DESELECT")
maison.select_set(True)
bpy.context.view_layer.objects.active = maison
uv = maison.data.uv_layers.new(name="atlas")
maison.data.uv_layers.active = uv
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(78), island_margin=0.0, area_weight=0.0, correct_aspect=True,
                         scale_to_bounds=False)
bpy.ops.uv.average_islands_scale()
bpy.ops.object.mode_set(mode="OBJECT")
# îlots du haut des murs et des dessus de murs ramenés à 35 % de leur taille dans l'atlas
bm = bmesh.new()
bm.from_mesh(maison.data)
uvl = bm.loops.layers.uv["atlas"]
lg = bm.faces.layers.int["genre"]
bm.faces.ensure_lookup_table()
parent = list(range(len(bm.faces)))


def racine(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


for e in bm.edges:
    if len(e.link_loops) != 2:
        continue
    l1, l2 = e.link_loops
    if (l1[uvl].uv - l2.link_loop_next[uvl].uv).length < 1e-6 and (l1.link_loop_next[uvl].uv - l2[uvl].uv).length < 1e-6:
        parent[racine(l1.face.index)] = racine(l2.face.index)
ilots = {}
for f in bm.faces:
    ilots.setdefault(racine(f.index), []).append(f)
reduits = 0
for faces in ilots.values():
    if all(f[lg] in (GENRE_MUR, GENRE_FACADE) and min(v.co.z for v in f.verts) >= COUPE_HAUT - 1e-3 for f in faces):
        loops = [l for f in faces for l in f.loops]
        c = sum((l[uvl].uv for l in loops), Vector((0, 0))) / len(loops)
        for l in loops:
            l[uvl].uv = c + (l[uvl].uv - c) * 0.35
        reduits += 1
bm.to_mesh(maison.data)
bm.free()
journal(f"{len(ilots)} îlots UV, {reduits} réduits (haut des murs)")
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
marge = 2.0 / A.tuile
bpy.ops.uv.pack_islands(udim_source="CLOSEST_UDIM", rotate=True, margin_method="FRACTION", margin=marge,
                        shape_method="CONCAVE")
bpy.ops.object.mode_set(mode="OBJECT")
journal("atlas UV prêt")

# ---------------------------------------------------------------- export de la géométrie


def ecrire_geometrie(chemin):
    """geometrie.bin, petit-boutiste :
    'MV3D', u32 version (1), u32 longueur de l'en-tête JSON, en-tête JSON (UTF-8, complété d'espaces à un multiple de 4),
    puis à la suite : positions u16 x 3 (normalisées dans la boîte de l'en-tête), normales i8 x 4, UV u16 x 2,
    genre u8 et objet u8 par sommet (u8 x 2), indices u32, traits u16 x 3 par extrémité (même boîte), puis une
    catégorie u8 par trait (voir traits_categories dans l'en-tête).
    Repère : celui du plan (x, y au sol, z la hauteur)."""
    me = maison.data
    me.calc_loop_triangles()
    try:
        normales = me.corner_normals
        nor = np.zeros(len(me.loops) * 3, dtype=np.float32)
        normales.foreach_get("vector", nor)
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
    lv = np.zeros(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    tl = np.zeros(len(me.loop_triangles) * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("loops", tl)
    tp = np.zeros(len(me.loop_triangles), dtype=np.int32)
    me.loop_triangles.foreach_get("polygon_index", tp)
    lp = np.repeat(tp, 3)
    mini, maxi = co.min(0), co.max(0)
    for a, b, _ in TRAITS:
        mini = np.minimum(mini, a)
        maxi = np.maximum(maxi, b)
        mini = np.minimum(mini, b)
        maxi = np.maximum(maxi, a)
    etendue = np.maximum(maxi - mini, 1e-6)
    qpos = np.round((co[lv[tl]] - mini) / etendue * 65535).astype(np.uint16)
    qnor = np.round(np.clip(nor[tl], -1, 1) * 127).astype(np.int8)
    quv = np.round(np.clip(uvs[tl], 0, 1) * 65535).astype(np.uint16)
    qg = np.stack([genre[lp].clip(0, 255), objet[lp].clip(0, 255)], 1).astype(np.uint8)
    cle = np.concatenate([qpos.view(np.uint8).reshape(-1, 6), qnor.view(np.uint8).reshape(-1, 3),
                          quv.view(np.uint8).reshape(-1, 4), qg], 1)
    uniques, inverse = np.unique(cle, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1).astype(np.uint32)
    n = len(uniques)
    pos = uniques[:, 0:6].copy().view(np.uint16).reshape(n, 3)
    no = np.concatenate([uniques[:, 6:9], np.zeros((n, 1), np.uint8)], 1)
    uvq = uniques[:, 9:13].copy().view(np.uint16).reshape(n, 2)
    go = uniques[:, 13:15]
    tr = np.array([[a, b] for a, b, _ in TRAITS], dtype=np.float32).reshape(-1, 3)
    cat = np.array([k for _, _, k in TRAITS], dtype=np.uint8)
    qtr = np.round((tr - mini) / etendue * 65535).astype(np.uint16)
    entete = {"sommets": int(n), "indices": int(len(inverse)), "traits": int(len(qtr) // 2),
              "boite": [mini.tolist(), maxi.tolist()], "objets": OBJETS,
              "lampes": [e for e, _ in LAMPES], "hauteur": H, "genres": {"surface": 0, "mur": 1, "socle": 2,
                                                                          "ecran": 3, "facade": 4, "lampe": 10},
              "traits_categories": {"mur": 0, "meuble": 1, "sol": 2, "lampe": 3, "porte": 4}}
    ej = json.dumps(entete, ensure_ascii=False).encode("utf-8")
    ej += b" " * (-len(ej) % 4)
    with open(chemin, "wb") as f:
        f.write(b"MV3D" + struct.pack("<II", 1, len(ej)) + ej)
        f.write(pos.astype("<u2").tobytes())
        f.write(no.astype(np.int8).tobytes())
        f.write(uvq.astype("<u2").tobytes())
        f.write(np.ascontiguousarray(go).tobytes())
        f.write(inverse.astype("<u4").tobytes())
        f.write(qtr.astype("<u2").tobytes())
        f.write(cat.tobytes())
    journal(f"geometrie.bin : {n} sommets, {len(inverse) // 3} triangles, {len(qtr) // 2} traits, "
            f"{Path(chemin).stat().st_size // 1024} Ko")


ecrire_geometrie(SORTIE / "geometrie.bin")
if A.etapes == "construire":
    if A.blend:
        bpy.ops.wm.save_as_mainfile(filepath=str(SORTIE / "maison.blend"))
    journal("étape construire terminée")
    sys.exit(0)

# ---------------------------------------------------------------- précalcul

scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
if A.dispositif == "GPU":
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for genre_disp in ("OPTIX", "CUDA", "HIP"):
        try:
            prefs.compute_device_type = genre_disp
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type == genre_disp]
            if gpus:
                # carte dédiée seule quand une puce intégrée est aussi vue (« Graphics » dans le nom)
                dediees = [d for d in gpus if "Graphics" not in d.name] or gpus
                for d in prefs.devices:
                    d.use = d in dediees
                gpus = dediees
                scene.cycles.device = "GPU"
                journal(f"dispositif {genre_disp} : {[d.name for d in gpus]}")
                break
        except TypeError:
            continue
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 8
scene.cycles.diffuse_bounces = 5
scene.cycles.glossy_bounces = 2
scene.cycles.transmission_bounces = 4
scene.cycles.sample_clamp_indirect = 10.0
scene.render.bake.margin = 4
scene.render.bake.margin_type = "EXTEND"

monde = bpy.data.worlds.new("monde")
scene.world = monde
monde.use_nodes = True
fond = monde.node_tree.nodes["Background"]

soleil_d = bpy.data.lights.new("soleil", "SUN")
soleil_d.energy = 4.0
soleil_d.angle = math.radians(1.5)
soleil = bpy.data.objects.new("soleil", soleil_d)
COLL.objects.link(soleil)
# soleil d'après-midi qui entre par les fenêtres : venant de l'extérieur de la première fenêtre déclarée
if S["fenetres"]:
    f0 = S["fenetres"][0]
    horiz, c, a, b = ligne(f0["segment"])
    cx = sum(sum(q[0] for q in p["polygone"]) / len(p["polygone"]) for p in S["pieces"]) / len(S["pieces"])
    cy = sum(sum(q[1] for q in p["polygone"]) / len(p["polygone"]) for p in S["pieces"]) / len(S["pieces"])
    entrant = Vector((0, 1 if cy > c else -1, 0)) if horiz else Vector((1 if cx > c else -1, 0, 0))
else:
    entrant = Vector((1, 0, 0))
direction = (entrant + Vector((0.0, 0.0, 0.0))).normalized()
direction = Vector((direction.x * math.cos(math.radians(28)) - direction.y * math.sin(math.radians(28)),
                    direction.x * math.sin(math.radians(28)) + direction.y * math.cos(math.radians(28)), 0))
direction.z = -math.tan(math.radians(32))
soleil.rotation_euler = direction.normalized().to_track_quat("-Z", "Y").to_euler()


def eclairage(nom):
    """Seule la lumière de la carte « nom » reste allumée."""
    for e, lo in LAMPES:
        lo.hide_render = e != nom
    soleil.hide_render = nom != "base_jour"
    if nom == "base_jour":
        fond.inputs["Color"].default_value = (0.42, 0.58, 0.85, 1)
        fond.inputs["Strength"].default_value = 1.6
    elif nom == "base_nuit":
        fond.inputs["Color"].default_value = (0.25, 0.33, 0.55, 1)
        fond.inputs["Strength"].default_value = 0.08
    else:
        fond.inputs["Strength"].default_value = 0.0


def noeud_cible(image):
    for mat in maison.data.materials:
        nt = mat.node_tree
        n = nt.nodes.get("cible") or nt.nodes.new("ShaderNodeTexImage")
        n.name = "cible"
        n.image = image
        for x in nt.nodes:
            x.select = False
        n.select = True
        nt.nodes.active = n


bpy.ops.object.select_all(action="DESELECT")
maison.select_set(True)
bpy.context.view_layer.objects.active = maison

# albédo : couleur des surfaces seule
journal("albédo")
img_alb = bpy.data.images.new("albedo", A.albedo, A.albedo, alpha=False, float_buffer=False)
img_alb.colorspace_settings.name = "sRGB"
noeud_cible(img_alb)
scene.cycles.samples = 16
scene.render.bake.margin = max(4, A.albedo // 128)
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_clear=True, margin=scene.render.bake.margin)
alb = np.zeros(A.albedo * A.albedo * 4, dtype=np.float32)
img_alb.pixels.foreach_get(alb)
alb = alb.reshape(A.albedo, A.albedo, 4)
# occlusion ambiante fine (contacts, joints, coins) cuite à la résolution de l'albédo : les cartes de lumière, bien
# moins fines, portent l'éclairage d'ensemble, l'occlusion garde les détails nets
journal("occlusion ambiante")
img_ao = bpy.data.images.new("ao", A.albedo, A.albedo, alpha=False, float_buffer=True)
img_ao.colorspace_settings.name = "Non-Color"
noeud_cible(img_ao)
monde_ao = bpy.data.worlds.new("monde_ao")
scene.world = monde_ao
monde_ao.light_settings.distance = 0.35
scene.cycles.samples = 96
bpy.ops.object.bake(type="AO", use_clear=True, margin=scene.render.bake.margin)
ao = np.zeros(A.albedo * A.albedo * 4, dtype=np.float32)
img_ao.pixels.foreach_get(ao)
ao = ao.reshape(A.albedo, A.albedo, 4)[:, :, 0]
np.save(SORTIE / "brut_ao.npy", ao.astype(np.float16))
# albédo en sRGB brut (pixels d'une image octets) : multiplier par ao^(0,6/2,2) revient à ao^0,6 en linéaire
alb[:, :, :3] *= np.clip(ao, 0, 1)[:, :, None] ** (0.6 / 2.2)
img_out = bpy.data.images.new("albedo_ao", A.albedo, A.albedo, alpha=False, float_buffer=False)
img_out.colorspace_settings.name = "sRGB"
img_out.pixels.foreach_set(alb.reshape(-1))
img_out.filepath_raw = str(SORTIE / "albedo.jpg")
img_out.file_format = "JPEG"
img_out.save(quality=90)
scene.world = monde
journal("albédo écrit")

# cartes de lumière
cartes = ["base_nuit", "base_jour"] + [e for e, _ in LAMPES]
if A.seulement:
    voulues = A.seulement.split(",")
    cartes = [c for c in cartes if c in voulues]
N = A.tuile
cols = math.ceil(math.sqrt(len(cartes)))
rangs = math.ceil(len(cartes) / cols)
planche = np.zeros((rangs * N, cols * N, 4), dtype=np.float32)
manifeste = {"tuile": N, "colonnes": cols, "rangees": rangs, "plage_rgbm": 8.0, "puissance_cuite_w": 40.0,
             "cartes": []}


def preparer_debruit(n):
    """Scène de compositing seule (aucun nœud de rendu) : Image, Denoise (OIDN), Composite, sortie EXR."""
    sc = bpy.data.scenes.new("debruit")
    sc.render.resolution_x = sc.render.resolution_y = n
    sc.render.resolution_percentage = 100
    sc.render.engine = "BLENDER_WORKBENCH"
    cam = bpy.data.objects.new("cam_debruit", bpy.data.cameras.new("cam_debruit"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.use_nodes = True
    sc.render.use_compositing = True
    sc.view_settings.view_transform = "Standard"
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    sc.render.image_settings.exr_codec = "ZIP"
    nt = sc.node_tree
    for x in list(nt.nodes):
        nt.nodes.remove(x)
    entree = nt.nodes.new("CompositorNodeImage")
    dn = nt.nodes.new("CompositorNodeDenoise")
    dn.use_hdr = True
    dn.prefilter = "ACCURATE"
    sortie = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(entree.outputs["Image"], dn.inputs["Image"])
    nt.links.new(dn.outputs["Image"], sortie.inputs["Image"])
    src = bpy.data.images.new("a_debruiter", n, n, alpha=True, float_buffer=True)
    src.colorspace_settings.name = "Non-Color"
    entree.image = src
    return sc, src


def debruiter(px):
    """Carte de lumière débruitée par OIDN. Les texels hors des îlots (alpha nul de la cuisson) restent tels quels."""
    n = px.shape[0]
    rgba = np.concatenate([px, np.ones((n, n, 1), np.float32)], 2)
    SRC.pixels.foreach_set(rgba.reshape(-1))
    SRC.update()
    chemin = str(SORTIE / "_debruit.exr")
    SC_DEBRUIT.render.filepath = chemin
    bpy.ops.render.render(write_still=True, scene=SC_DEBRUIT.name)
    im = bpy.data.images.load(chemin, check_existing=False)
    im.colorspace_settings.name = "Non-Color"
    out = np.zeros(n * n * 4, dtype=np.float32)
    im.pixels.foreach_get(out)
    bpy.data.images.remove(im)
    return np.maximum(out.reshape(n, n, 4)[:, :, :3], 0)


img = bpy.data.images.new("lumiere", N, N, alpha=False, float_buffer=True)
img.colorspace_settings.name = "Non-Color"
noeud_cible(img)
scene.render.bake.margin = 4
scene.cycles.samples = A.echantillons
R = manifeste["plage_rgbm"]
if A.debruit:
    SC_DEBRUIT, SRC = preparer_debruit(N)
for k, nom in enumerate(cartes):
    eclairage(nom)
    t = time.time()
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, use_clear=True, margin=4)
    px = np.zeros(N * N * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(N, N, 4)[:, :, :3]
    np.save(SORTIE / f"brut_{k:02d}.npy", px.astype(np.float16))
    if A.debruit:
        px = debruiter(px)
    m = px.max(axis=2)
    vivant = m[m > 1e-6]
    # échelle : le 99,5e centile de la carte vaut 1, le RGBM couvre jusqu'à R fois plus
    echelle = float(np.percentile(vivant, 99.5)) if vivant.size else 1.0
    echelle = max(echelle, 1e-6)
    v = np.clip(px / echelle, 0, R)
    mm = np.clip(np.ceil(v.max(axis=2) / R * 255) / 255, 1 / 255, 1)
    rgb = v / (mm[:, :, None] * R)
    tuile = np.concatenate([rgb, mm[:, :, None]], 2)
    rr, cc = divmod(k, cols)
    # pixels de Blender : rangée 0 en bas, comme le v des UV. La planche garde ce sens, la page lit l'image
    # retournée (imageOrientation « flipY »).
    planche[rr * N:(rr + 1) * N, cc * N:(cc + 1) * N] = tuile
    manifeste["cartes"].append({"nom": nom, "tuile": k, "echelle": echelle})
    journal(f"carte {k + 1}/{len(cartes)} {nom} : {time.time() - t:.0f} s, échelle {echelle:.4g}")
pl = bpy.data.images.new("planche", cols * N, rangs * N, alpha=True, float_buffer=False)
pl.colorspace_settings.name = "Non-Color"
pl.alpha_mode = "STRAIGHT"
pl.pixels.foreach_set(planche.reshape(-1))
pl.filepath_raw = str(SORTIE / "lumieres.png")
pl.file_format = "PNG"
pl.save()
(SORTIE / "lumieres.json").write_text(json.dumps(manifeste, ensure_ascii=False, indent=1), encoding="utf-8")
if A.blend:
    bpy.ops.wm.save_as_mainfile(filepath=str(SORTIE / "maison.blend"))
journal("fini")
