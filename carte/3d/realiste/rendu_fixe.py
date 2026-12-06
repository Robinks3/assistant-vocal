"""Rendu Cycles final de la maquette sous l'angle de l'accueil, pour la planche « vue fixe à deux images ».

Lit maison.blend écrit par cuire_blender.py (--blend), coupe les murs à la hauteur voulue et bouche leur tranche,
retire le plafond de précalcul, allume toutes les lampes en blanc chaud et rend une image. Écrit aussi la
projection à l'écran du polygone de chaque pièce (pieces_ecran.json), qui sert aux masques de la recomposition.
La caméra suit la règle du prototype (azimut, élévation, champ de 38 degrés, distance de la vue d'ensemble).

Usage : blender -b maison.blend --python carte/3d/realiste/rendu_fixe.py -- --scene scene.json --sortie dossier
        [--largeur 1280 --hauteur 800 --echantillons 512 --murs 1.2 --cadre 1.25 --cible -1]
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

ap = argparse.ArgumentParser()
ap.add_argument("--scene", required=True)
ap.add_argument("--sortie", required=True)
ap.add_argument("--largeur", type=int, default=1280)
ap.add_argument("--hauteur", type=int, default=800)
ap.add_argument("--echantillons", type=int, default=512)
ap.add_argument("--murs", type=float, default=1.2)
ap.add_argument("--cadre", type=float, default=1.25)
ap.add_argument("--cible", type=float, default=-1.0)
ap.add_argument("--azimut", type=float, default=-31.5)
ap.add_argument("--elevation", type=float, default=37.3)
A = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
S = json.loads(Path(A.scene).read_text(encoding="utf-8"))
SORTIE = Path(A.sortie)
SORTIE.mkdir(parents=True, exist_ok=True)
H = S["hauteur"]
scene = bpy.data.scenes["Scene"]

# ------------------------------------------------ géométrie : plafond retiré, murs coupés et bouchés
if "plafond" in bpy.data.objects:
    bpy.data.objects.remove(bpy.data.objects["plafond"])
maison = bpy.data.objects["maison"]
bm = bmesh.new()
bm.from_mesh(maison.data)
lg = bm.faces.layers.int.get("genre")
# plafonniers (diffuseurs collés au plafond) : retirés comme dans la page quand les murs sont coupés
haut = [f for f in bm.faces if f[lg] >= 10 and f.calc_center_median().z > H - 0.2]
bmesh.ops.delete(bm, geom=haut, context="FACES")
murs = [f for f in bm.faces if f[lg] in (1, 4)]
geom = list({v for f in murs for v in f.verts}) + list({e for f in murs for e in f.edges}) + murs
res = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, A.murs), plane_no=(0, 0, 1), clear_outer=True)
bord = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge) and e.is_boundary]
avant = set(bm.faces)
bmesh.ops.holes_fill(bm, edges=bord, sides=0)
for f in bm.faces:
    if f not in avant:
        f[lg] = 1
        f.normal_update()
        if f.normal.z < 0:
            f.normal_flip()
bm.to_mesh(maison.data)
bm.free()
maison.data.update()

# ------------------------------------------------ lumière : toutes les lampes en blanc chaud, nuit bleutée
for o in bpy.data.objects:
    if o.type == "LIGHT":
        allume = o.name.startswith("lum_")
        o.hide_render = not allume
        if allume:
            o.data.color = (1.0, 0.72, 0.45)
            o.data.energy = 40.0
monde = scene.world
if monde and monde.node_tree:
    fond = monde.node_tree.nodes.get("Background")
    if fond:
        fond.inputs["Color"].default_value = (0.25, 0.33, 0.55, 1)
        fond.inputs["Strength"].default_value = 0.03

# ------------------------------------------------ caméra, même règle que le prototype
E = S["emprise"]
CX, CY = (E["xmin"] + E["xmax"]) / 2, (E["ymin"] + E["ymax"]) / 2
asp = A.largeur / A.hauteur
f = math.tan(math.radians(38 / 2))
w, h = E["xmax"] - E["xmin"], E["ymax"] - E["ymin"]
d = (1.05 * max(h / 2 / f, w / 2 / f / asp) + 3) / A.cadre
az, el = math.radians(A.azimut), math.radians(A.elevation)
# repère de la page : x = X - CX, y = Z, z = -(Y - CY)
tx, ty, tz = 0.0, A.cible, 0.0
px, py, pz = tx + d * math.cos(el) * math.sin(az), ty + d * math.sin(el), tz + d * math.cos(el) * math.cos(az)
pos = Vector((px + CX, CY - pz, py))
cible = Vector((tx + CX, CY - tz, ty))
cam = bpy.data.objects.new("cam_fixe", bpy.data.cameras.new("cam_fixe"))
scene.collection.objects.link(cam)
cam.location = pos
cam.rotation_euler = (cible - pos).to_track_quat("-Z", "Y").to_euler()
cam.data.sensor_fit = "VERTICAL"
cam.data.angle_y = math.radians(38)
cam.data.clip_start, cam.data.clip_end = 0.1, 200
scene.camera = cam

# ------------------------------------------------ rendu
r = scene.render
r.engine = "CYCLES"
r.resolution_x, r.resolution_y, r.resolution_percentage = A.largeur, A.hauteur, 100
r.film_transparent = False
r.image_settings.file_format = "PNG"
scene.cycles.samples = A.echantillons
scene.cycles.use_denoising = True
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.view_settings.exposure = 0.6
prefs = bpy.context.preferences.addons["cycles"].preferences
for typ in ("OPTIX", "CUDA", "HIP"):
    try:
        prefs.compute_device_type = typ
        prefs.get_devices()
        gpus = [x for x in prefs.devices if x.type == typ and "Graphics" not in x.name]
        if gpus:
            for x in prefs.devices:
                x.use = x in gpus
            scene.cycles.device = "GPU"
            print("dispositif", typ, [x.name for x in gpus], flush=True)
            break
    except TypeError:
        continue
r.filepath = str(SORTIE / "fixe_allume.png")
bpy.ops.render.render(write_still=True)

# ------------------------------------------------ pièces projetées à l'écran (pixels, origine en haut à gauche)
ecran = {}
for p in S["pieces"]:
    pts = []
    for x, y in p["polygone"]:
        v = world_to_camera_view(scene, cam, Vector((x, y, 0.0)))
        pts.append([round(v.x * A.largeur, 1), round((1 - v.y) * A.hauteur, 1)])
    ecran[p["id"]] = {"type": p.get("type"), "polygone": pts}
(SORTIE / "pieces_ecran.json").write_text(json.dumps(ecran, ensure_ascii=False, indent=1), encoding="utf-8")
print("fini", flush=True)
