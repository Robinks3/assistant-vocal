# Données cuites de la vue 3D réaliste, format 2.1

Ce que la chaîne de `carte/3d/realiste/` écrit dans `carte/realiste/` de la configuration, et ce que la page doit
en faire. Une page qui suit ce document affiche la même image que `prototype_modele.html`. Tout changement de ce
format change son numéro ici et dans `VERSION.md`.

## Fichiers

| Fichier | Écrit par | Contenu |
|---|---|---|
| `geometrie.bin` | `cuire_blender.py` | Maillage unique de l'appartement, traits du plan bleu |
| `albedo.jpg` | `cuire_blender.py` | Couleur des surfaces, atlas de 2048 px sur les UV de `geometrie.bin` |
| `lumieres.png` | `cuire_blender.py` | Planche des cartes de lumière en RGBM, tuiles de 512 px |
| `lumieres.json` | `cuire_blender.py` | Manifeste de la planche |
| `matieres.bin` | `exporter_matieres.py` | Rôle de matière de chaque sommet, pour le grain répété |
| `grain/` | `assembler.py --textures` | Textures du grain, une image par rôle et `grain.json` |
| `SOURCES.md` | à la main | Origine et licence des photos du grain |

Les photos d'origine du grain (Poly Haven, CC0) restent hors des dépôts. `assembler.py --textures dossier` les
réduit une fois dans `grain/`, puis chaque assemblage relit `grain/` sans le dossier des photos. Format 2.1 : ajout de
`grain/`, rien d'autre ne change par rapport au format 2.

## geometrie.bin

Petit-boutiste. `MV3D`, u32 version (1), u32 longueur L de l'en-tête, en-tête JSON UTF-8 de L octets (complété
d'espaces à un multiple de 4), puis à la suite, pour n sommets, i indices et t traits :

- positions : u16 x 3 par sommet, à ramener dans `boite` de l'en-tête (`mini + q / 65535 * (maxi - mini)`) ;
- normales : i8 x 4 par sommet (x, y, z sur 127, le quatrième octet est vide) ;
- UV de l'atlas : u16 x 2 par sommet, sur 65535, v vers le haut ;
- genre et objet : u8 x 2 par sommet ;
- indices : u32 x i, triangles ;
- traits : u16 x 3 par extrémité, deux extrémités par trait, même boîte que les positions ;
- catégories des traits : u8 x t.

Repère : celui du plan (x, y au sol, z la hauteur, en mètres). La page passe en repère three.js par
`(x - CX, z, -(y - CY))`, où `CX`, `CY` sont le centre de `repere.emprise` de `pieces.json`.

En-tête : `sommets`, `indices`, `traits`, `boite` ([mini], [maxi]), `objets` (id de meuble par numéro d'objet),
`lampes` (entités dans l'ordre des diffuseurs), `hauteur` (plafond), `genres` et `traits_categories`.

Genres : 0 surface, 1 mur, 2 socle, 3 écran, 4 façade, 10 + k diffuseur ou abat-jour de la lampe k de
`lampes`. Catégories de traits : 0 mur, 1 meuble, 2 sol, 3 lampe, 4 porte.

## lumieres.png et lumieres.json

Planche de `colonnes` x `rangees` tuiles de `tuile` px. Rangée 0 en bas, comme le v des UV : la page décode l'image
retournée (`createImageBitmap`, `imageOrientation: "flipY"`), sans prémultiplier l'alpha ni convertir les couleurs.

Chaque tuile est une carte d'éclairement diffus (direct et indirect, débruité) sur les UV de l'atlas, en RGBM :
`E = rgb * a * plage_rgbm`, puis multipliée par l'`echelle` de la carte (le 99,5e centile de la carte vaut 1).

`cartes` : `{nom, tuile, echelle}`. `base_nuit` (ciel de nuit par les fenêtres), `base_jour` (ciel de jour), puis une
carte par lampe, nommée par son entité Home Assistant, cuite à `puissance_cuite_w` en blanc.

## matieres.bin

Un octet par sommet de `geometrie.bin`, dans le même ordre. Rôles : 0 aucun, 1 parquet, 2 carrelage, 3 enduit,
4 tissu du canapé, 5 linge, 6 tapis, 7 bois. Sans ce fichier, la page n'applique aucun grain.

Avec `cuire_blender.py --grain page`, ces matières sont cuites unies dans l'atlas : le motif vient seulement de la
page. Une cuisson `--grain atlas` (par défaut) garde son motif cuit et ne doit pas recevoir de grain trop fort.

## grain/

Une image JPEG de 512 px en niveaux de gris par rôle, nommée par le rôle (`parquet.jpg`, `carrelage.jpg`, `enduit.jpg`,
`tissu_canape.jpg`, `linge.jpg`, `tapis.jpg`, `bois.jpg`). Luminance linéaire de la photo divisée par sa moyenne, codée
`0,5 = 1`, répétable sans raccord visible, rangée bas en haut comme le v des UV (à charger sans retournement).

`grain.json` : `roles` (même liste que `matieres.bin`, rôle 0 vide), `cote` (512), `tailles` (taille réelle de chaque
photo en mètres, `[largeur, hauteur]`, dans l'ordre des rôles 1 à 7) et `sources` (asset, page, licence, auteurs).
Sans `grain/`, la page n'applique aucun grain.

## Composition dans la page

Pour un pixel de surface d'UV `uv`, de position `P` et de normale `N` :

```
albedo = texture(albedo.jpg, uv)                                    (sRGB décodé en linéaire)
si matiere > 0 : albedo *= mix(1, grain, uDetail)
E = carte(base_nuit) * echelle * ambiance * (1 - jour)
  + carte(base_jour) * echelle * 0,6 * jour
  + ciel * jour * (0,35 + 0,65 * max(N.y, 0))                       (ciel = 0,12)
  + somme des lampes allumées : carte(lampe) * echelle * PUISSANCE[type] * niveau * couleur
couleur = albedo * E + reflet des lampes sur les surfaces tournées vers le haut
```

`PUISSANCE` : suspension 2,0, plafonnier 1,4, lampe 0,6. Niveau : carré de la luminosité de HA (0 à 1). Couleur :
`rgb_color` de HA, sinon la température de couleur (2700 K par défaut). Le terme `ciel` simule le jour qui tombe dans les pièces sans fenêtre, ouvertes
par le haut quand les murs sont coupés (sans lui, une salle de bain sans fenêtre reste noire en plein jour).
Sortie : tone mapping AgX, exposition 0,9 la
nuit et 3,0 le jour (interpolées par `jour`), ambiance de nuit 30. Façades (genre 4) et socle (genre 2) :
luminance seule de l'ambiance, multipliée par 0,08.

Grain : texture tableau R8, une couche par rôle (couche 0 vide), 512 px, répétée, avec mipmaps. Valeur stockée
`0,5 = 1`, la page lit `r * 2`. Coordonnées en mètres du plan, projetées sur la face dominante de la normale :
`(x, y)` pour un sol ou un dessus, `(y, z)` pour une face tournée vers x, `(x, z)` sinon, divisées par la taille
réelle de la photo du rôle (`details.tailles`, en mètres).

Murs coupés : les genres 1 et 4 au-dessus de `uCoupe` sont écartés, les diffuseurs collés au plafond aussi dès que
les murs sont coupés, et la tranche reçoit un liseré `uSection` x `uLisere` sur 1,2 cm.

## Réglages exposés

`maison3d.reglage(nom, valeur)` règle un uniforme du rendu : `uDetail` (force du grain, 1 par défaut), `uFacade`,
`uSection`, `uLisere`, `uBrillance`, `uCiel` (recalculé à chaque changement de `jour`, réglable par le paramètre d'adresse `ciel`). Le reste de l'API `maison3d` (`etat`, `etats`, `poser`, `jour`, `murs`, `mode`,
`rotation`, `ambiance`, `exposition`, `cadence`, `lampes`, `mesures`, `capturer`) est celui du prototype.
