"""carte/3d/generer_3d.py : tourne de bout en bout sur config-exemple/ et donne deux fois la même sortie.

Le test travaille sur une copie en dossier temporaire : rien n'est écrit dans config-exemple/."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
EXEMPLE = RACINE / "config-exemple"
SCRIPT = RACINE / "carte" / "3d" / "generer_3d.py"


@pytest.fixture()
def copie(tmp_path):
    """Copie légère de la configuration d'exemple (maison.json et carte/, sans le dictionnaire généré)."""
    dest = tmp_path / "config"
    dest.mkdir()
    shutil.copy2(EXEMPLE / "maison.json", dest / "maison.json")
    shutil.copytree(EXEMPLE / "carte", dest / "carte", ignore=shutil.ignore_patterns("modele.glb"))
    return dest


def lancer(config):
    env = dict(os.environ, ASSISTANT_VOCAL_CONFIG=str(config))
    return subprocess.run([sys.executable, "-I", str(SCRIPT)], cwd=config, env=env, capture_output=True,
                          text=True, timeout=120)


def sorties(config):
    return (config / "carte" / "modele.glb", config / "genere" / "android" / "maison3d" / "vue3d.html")


def test_c11_tourne_de_bout_en_bout_sur_l_exemple(copie):
    r = lancer(copie)
    assert r.returncode == 0, r.stderr
    glb, page = sorties(copie)
    assert glb.read_bytes()[:4] == b"glTF" and glb.stat().st_size > 1000
    html = page.read_text(encoding="utf-8")
    meubles = json.loads((copie / "carte" / "meubles.json").read_text(encoding="utf-8"))
    assert meubles["version"] in html and "{{" not in html and "/*SCENE*/" not in html and "/*THREE*/" not in html
    assert "modele.glb" in r.stdout and "nœuds" in r.stdout


def test_s_l5_la_page_porte_le_retour_d_etat(copie):
    """0.42.0 : couche neutralisante sous la tache, pas de halo dans la maison entière, état posé sans animation
    quand la page est en pause (requestAnimationFrame gelé par la WebView masquée)."""
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    # couche neutralisante, réglée par jeu de teintes
    assert "neutre" in html and html.count("forceNeutre") >= 3
    # maison entière : plus de halo ni de tache, et le calcul est refait à chaque changement de vue
    assert "grandEtat.actif && !grandEtat.piece" in html
    assert "!vueEntiere && lp.halo.material.opacity" in html and "!vueEntiere && lp.flaque.material.opacity" in html
    assert html.count("majVueEntiere()") >= 3
    # état reçu en pause : posé tout de suite
    assert "if (enPause) instant = true;" in html
    # kelvins convertis par la page, couleur de la lampe prise telle que l'appli l'envoie
    assert "kelvinVersCouleur(a.color_temp_kelvin)" in html and "a.rgb_color" in html


def test_s_l8_toucher_la_carte_des_mesures_est_designe_a_l_appli(copie):
    """La carte des mesures de la pièce choisie est touchable : la page désigne le genre `mesures` avec l'id de la pièce,
    sauf pièce protégée ou sans capteur (aucune ligne), pour que l'appli ouvre le graphique de l'air."""
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    assert 'genre: "mesures", id: grandEtat.piece' in html
    assert 'mc.statut !== "protegee" && mc.statut !== "aucun"' in html
    # le hit-test passe avant la désignation d'une pièce par le sol
    debut = html.index("function designer(x, y)")
    assert debut < html.index('genre: "mesures"') < html.index("lanceur.setFromCamera(new T.Vector2(x / innerWidth", debut)


def test_s_l7_la_page_porte_les_mesures_par_piece(copie):
    """Mesures dans la vue 3D : pastille sous le nom de chaque pièce, carton de la pièce choisie, message du pont
    `mesures`, tout échappé, couleur validée, et aucune requête réseau dans la page."""
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    # le pont : export, message, carton
    assert "choisir, etiquettes, pastilles, mesures," in html
    assert "mesures: [d =>" in html and 'id="mesures"' in html and "function rendreMesures()" in html
    # la pastille de l'étiquette ne prend que le texte et la couleur envoyés par l'appli, échappés et validés
    assert "q.mesure.texte" in html and "couleurSure(q.mesure.couleur)" in html
    assert "#[0-9A-Fa-f]{6}" in html
    # pièce protégée ou sans capteur : seulement le texte, jamais de lignes de valeurs
    assert 'm.statut === "protegee" || m.statut === "aucun"' in html
    # la carte s'efface en quittant la maison en grand ou en choisissant la vue entière
    assert html.count("grandEtat.mesures = null") >= 2
    # toujours un mot à côté de la couleur
    assert "l.mot" in html
    # pas de réseau dans le code de la page (la bibliothèque 3D embarquée n'est pas concernée)
    modele = (SCRIPT.parent / "vue3d_modele.html").read_text(encoding="utf-8")
    assert "fetch(" not in modele and "XMLHttpRequest" not in modele and "WebSocket" not in modele


def test_s_w5_la_page_generee_porte_le_mode_developpeur_transmis_par_l_hote(copie):
    """Client web 0.8.0 : l'hôte transmet l'état du mode développeur par un message booléen à schéma strict. La page
    cache sa version et son panneau de démonstration quand il est coupé, et ne lit jamais le stockage elle-même."""
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    assert "modeDeveloppeur: [d => [bo(d.actif)], a => window.vue3d.modeDeveloppeur(a)]," in html
    assert "modeDeveloppeur: 0" in html and 'classList.toggle("sans-dev", !actif)' in html
    assert "body.sans-dev #version, body.sans-dev #panneau { display: none; }" in html
    assert "localStorage" not in html


def test_c11_deux_executions_donnent_la_meme_sortie(copie):
    premiere = []
    for _ in range(2):
        r = lancer(copie)
        assert r.returncode == 0, r.stderr
        glb, page = sorties(copie)
        premiere.append((glb.read_bytes(), page.read_bytes()))
        shutil.rmtree(copie / "genere")
        glb.unlink()
    assert premiere[0] == premiere[1]


def test_c11_le_script_n_ecrit_que_dans_la_configuration_pointee(copie):
    avant = {p.relative_to(EXEMPLE) for p in EXEMPLE.rglob("*") if p.is_file()}
    assert lancer(copie).returncode == 0
    apres = {p.relative_to(EXEMPLE) for p in EXEMPLE.rglob("*") if p.is_file()}
    assert avant == apres


def test_c11_plan_absent_donne_un_message_clair(tmp_path):
    vide = tmp_path / "vide"
    vide.mkdir()
    shutil.copy2(EXEMPLE / "maison.json", vide / "maison.json")
    r = lancer(vide)
    assert r.returncode != 0 and "pieces.json" in r.stderr and "config-exemple/carte/" in r.stderr


# ---------- rendu réaliste (0.10.0) ----------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def cuisson_factice(config, gros=False, lampes_cuites=None):
    """Une cuisson minimale : en-tête MV3D, deux images et le manifeste des cartes de lumière. [gros] : des PNG de 4 Mo,
    pour obtenir plusieurs morceaux."""
    d = config / "carte" / "realiste"
    d.mkdir(parents=True)
    lampes = [l["entite"] for l in json.loads((config / "carte" / "lampes.json").read_text(encoding="utf-8"))["lampes"]]
    haut = json.loads((config / "carte" / "meubles.json").read_text(encoding="utf-8"))["hauteur_plafond"]
    entete = json.dumps({"sommets": 5, "indices": 0, "lampes": lampes if lampes_cuites is None else lampes_cuites,
                         "hauteur": haut}).encode("utf-8")
    entete += b" " * (-len(entete) % 4)
    (d / "geometrie.bin").write_bytes(b"MV3D" + (1).to_bytes(4, "little") + len(entete).to_bytes(4, "little") + entete + b"\x01\x02" * 50)
    (d / "albedo.jpg").write_bytes(JPEG)
    (d / "lumieres.png").write_bytes(PNG + (os.urandom(4_000_000) if gros else b""))
    (d / "lumieres.json").write_text(json.dumps({"tuile": 8, "colonnes": 2, "rangees": 1, "plage_rgbm": 8.0,
                                                 "cartes": [{"nom": "base_nuit", "tuile": 0, "echelle": 1.0}]}), encoding="utf-8")
    return d


def donnees_page(config):
    """Le descriptor `realiste` embarqué dans la page générée, ou None."""
    html = sorties(config)[1].read_text(encoding="utf-8")
    debut = html.index("const DONNEES = ") + len("const DONNEES = ")
    scene, _ = json.JSONDecoder().raw_decode(html[debut:])
    return scene.get("realiste")


def test_r1_sans_cuisson_la_page_garde_le_rendu_en_paves(copie):
    """config-exemple/ n'a pas de carte/realiste/ : aucune donnée, aucun fichier, la page ne cherche rien."""
    assert lancer(copie).returncode == 0
    assert donnees_page(copie) is None
    assert not (sorties(copie)[1].parent / "realiste").exists()


def test_r2_la_cuisson_est_rangee_en_morceaux_sous_le_garde_fou(copie):
    cuisson_factice(copie, gros=True)
    r = lancer(copie)
    assert r.returncode == 0, r.stderr
    desc = donnees_page(copie)
    assert desc and desc["types"] == {"albedo": "image/jpeg", "lumieres": "image/png"}
    assert desc["lumieres"]["tuile"] == 8 and len(desc["cuisson"]) == 8
    dossier = sorties(copie)[1].parent
    fichiers = sorted((dossier / "realiste").glob("*.js"))
    assert fichiers and max(f.stat().st_size for f in fichiers) < 5 * 1024 * 1024
    assert len(desc["morceaux"]["lumieres"]) >= 2
    # chaque morceau annoncé existe, et recoller les morceaux redonne l'octet près le fichier de la cuisson
    import base64
    import re
    for nom, source in (("geometrie", "geometrie.bin"), ("albedo", "albedo.jpg"), ("lumieres", "lumieres.png")):
        texte = ""
        for rang, chemin in enumerate(desc["morceaux"][nom]):
            m = re.fullmatch(r'window\.__realiste&&window\.__realiste\("(\w+)",(\d+),"([A-Za-z0-9+/=]*)","([0-9a-f]{8})"\);\n',
                             (dossier / chemin).read_text(encoding="ascii"))
            assert m and m.group(1) == nom and int(m.group(2)) == rang and m.group(4) == desc["cuisson"]
            texte += m.group(3)
        assert base64.b64decode(texte) == (copie / "carte" / "realiste" / source).read_bytes()


def test_r3_cuisson_incomplete_ou_illisible_retombe_sur_les_paves(copie):
    d = cuisson_factice(copie)
    assert lancer(copie).returncode == 0 and donnees_page(copie)
    # un fichier manquant : message sur stderr, plus de données, et les anciens morceaux sont retirés
    (d / "lumieres.png").unlink()
    r = lancer(copie)
    assert r.returncode == 0 and "lumieres.png" in r.stderr and "ignoré" in r.stderr
    assert donnees_page(copie) is None and not list((sorties(copie)[1].parent / "realiste").glob("*.js"))
    # une géométrie qui n'est pas du MV3D
    (d / "lumieres.png").write_bytes(PNG)
    (d / "geometrie.bin").write_bytes(b"autre chose")
    assert lancer(copie).returncode == 0 and donnees_page(copie) is None
    # une image qui n'est ni PNG ni JPEG
    (d / "geometrie.bin").write_bytes(b"MV3D" + b"\x00" * 20)
    (d / "albedo.jpg").write_bytes(b"GIF89a")
    assert lancer(copie).returncode == 0 and donnees_page(copie) is None


def test_r4_la_cuisson_retiree_efface_les_morceaux_generes(copie):
    d = cuisson_factice(copie)
    assert lancer(copie).returncode == 0
    dossier = sorties(copie)[1].parent / "realiste"
    assert list(dossier.glob("*.js"))
    shutil.rmtree(d)
    assert lancer(copie).returncode == 0
    assert not list(dossier.glob("*.js")) and donnees_page(copie) is None


def test_r5_la_sortie_avec_cuisson_est_identique_d_une_execution_a_l_autre(copie):
    cuisson_factice(copie)
    sortie = []
    for _ in range(2):
        assert lancer(copie).returncode == 0
        page = sorties(copie)[1]
        sortie.append((page.read_bytes(), {f.name: f.read_bytes() for f in (page.parent / "realiste").glob("*.js")}))
    assert sortie[0] == sortie[1]


def test_r6_la_page_a_ses_gardes_de_repli(copie):
    """Le rendu réaliste ne s'installe ni avec ?realiste=0, ni sans
    cibles de rendu flottantes, et un shader refusé par le GPU le défait : la page reste celle des pavés. Elle attend le
    chargement (ou son abandon) avant d'annoncer qu'elle est prête, sans jamais appeler le réseau. Dans le client web,
    elle est prête tout de suite et demande ses morceaux à l'hôte (0.67.0)."""
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    assert '!R || params.get("realiste") === "0"' in html
    assert "if (INTEGRE) await reelDemander(R);" in html
    assert "EXT_color_buffer_float" in html and "ERREUR_SHADER.v" in html
    assert "catch (e)" in html and "rendu réaliste abandonné" in html
    assert "Promise.race([chargerReel()" in html
    # la sécurité reste dans l'appli : la page ne change jamais un état elle-même quand le pont existe
    assert "pont.basculer(entite, voulu)" in html
    for appel in ("fetch(", "XMLHttpRequest", "WebSocket", "import("):
        assert appel not in html[html.index("rendu réaliste (0.10.0)"):], appel


def test_r7_les_scripts_de_la_page_se_lisent(copie):
    """Une erreur de syntaxe dans la page ne se verrait qu'au premier chargement sur la tablette."""
    import shutil as _sh
    node = _sh.which("node")
    if not node:
        pytest.skip("node absent")
    cuisson_factice(copie)
    assert lancer(copie).returncode == 0
    html = sorties(copie)[1].read_text(encoding="utf-8")
    blocs = [b for b in __import__("re").findall(r"<script>(.*?)</script>", html, flags=16) if b.strip()]
    assert len(blocs) >= 2
    verif = copie / "verif.js"
    verif.write_text("const fs=require('fs');for(const f of process.argv.slice(2)){new (require('vm').Script)(fs.readFileSync(f,'utf8'),{filename:f});}",
                     encoding="utf-8")
    fichiers = []
    for i, b in enumerate(blocs):
        f = copie / f"bloc{i}.js"
        f.write_text(b, encoding="utf-8")
        fichiers.append(str(f))
    r = subprocess.run([node, str(verif), *fichiers], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_r8_cuisson_perimee_ou_manifeste_incomplet_est_ignore(copie):
    """Plan modifié depuis la cuisson, ou manifeste incomplet ou illisible : repli sur les pavés avec un message."""
    noms = [l["entite"] for l in json.loads((copie / "carte" / "lampes.json").read_text(encoding="utf-8"))["lampes"]]
    d = cuisson_factice(copie, lampes_cuites=noms[:-1])
    r = lancer(copie)
    assert r.returncode == 0 and "ne correspond plus" in r.stderr and donnees_page(copie) is None
    shutil.rmtree(d)
    d = cuisson_factice(copie)
    assert lancer(copie).returncode == 0 and donnees_page(copie)
    (d / "lumieres.json").write_text(json.dumps({"tuile": 8}), encoding="utf-8")
    r = lancer(copie)
    assert r.returncode == 0 and "incomplet" in r.stderr and donnees_page(copie) is None
    (d / "lumieres.json").write_text("pas du json", encoding="utf-8")
    r = lancer(copie)
    assert r.returncode == 0 and "illisible" in r.stderr and donnees_page(copie) is None


ROLES = ["", "parquet", "carrelage", "enduit", "tissu_canape", "linge", "tapis", "bois"]


def grain_factice(d, sommets=5):
    """matieres.bin (un octet par sommet) et grain/ au format 2.1."""
    (d / "matieres.bin").write_bytes(bytes([1, 2, 3, 0, 7])[:sommets] + b"\x00" * max(0, sommets - 5))
    g = d / "grain"
    g.mkdir(exist_ok=True)
    for r in ROLES[1:]:
        (g / f"{r}.jpg").write_bytes(JPEG)
    (g / "grain.json").write_text(json.dumps({"roles": ROLES, "cote": 512, "tailles": [[1.0, 1.0]] * 7}), encoding="utf-8")


def test_r9_le_grain_facultatif_est_range_avec_les_matieres(copie):
    d = cuisson_factice(copie)
    assert lancer(copie).returncode == 0 and donnees_page(copie)["grain"] is None
    grain_factice(d)
    r = lancer(copie)
    assert r.returncode == 0, r.stderr
    desc = donnees_page(copie)
    assert desc["grain"] == {"roles": ROLES, "cote": 512, "tailles": [[1.0, 1.0]] * 7}
    assert {"matieres"} | {"grain_" + x for x in ROLES[1:]} <= set(desc["morceaux"])


def test_r10_grain_incoherent_ou_illisible_laisse_la_page_sans_grain(copie):
    d = cuisson_factice(copie)
    grain_factice(d)
    # matieres.bin d'un autre plan : le rendu réaliste reste, sans grain
    (d / "matieres.bin").write_bytes(b"\x01" * 9)
    r = lancer(copie)
    assert r.returncode == 0 and "grain ignoré" in r.stderr
    desc = donnees_page(copie)
    assert desc and desc["grain"] is None and "matieres" not in desc["morceaux"]
    # une image de grain qui n'est pas un JPEG, puis un grain.json illisible
    (d / "matieres.bin").write_bytes(bytes([1, 2, 3, 0, 7]))
    (d / "grain" / "bois.jpg").write_bytes(b"GIF89a")
    r = lancer(copie)
    assert "grain ignoré" in r.stderr and donnees_page(copie)["grain"] is None
    (d / "grain" / "bois.jpg").write_bytes(JPEG)
    (d / "grain" / "grain.json").write_text("pas du json", encoding="utf-8")
    assert "grain ignoré" in lancer(copie).stderr and donnees_page(copie)["grain"] is None
    # sans le dossier grain/
    shutil.rmtree(d / "grain")
    assert "grain ignoré" in lancer(copie).stderr and donnees_page(copie)


def test_machines_a_hublot_reconnues_par_leur_nom():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "carte" / "3d" / "realiste"))
    import preparer
    assert preparer.forme_de({"id": "lave_linge"}) == ("hublot", "laque")
    assert preparer.forme_de({"id": "seche_linge"}) == ("hublot", "laque")
    assert preparer.forme_de({"id": "lavabo_1"})[0] == "lavabo"


def _modules_carte():
    for d in (RACINE / "carte" / "3d", RACINE / "carte" / "3d" / "realiste"):
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))
    import generer_3d
    import preparer
    return generer_3d, preparer


INTERIEUR = {"id": "salon", "type": "sejour", "polygone": [[0, 0], [4, 0], [4, 3], [0, 3]]}
TERRASSE = {"id": "terrasse", "type": "exterieur", "polygone": [[4, 0], [6, 0], [6, 3], [4, 3]],
            "garde_corps": [{"segment": [[6, 0], [6, 3]], "hauteur": 1.1}, {"segment": [[4, 0], [6, 0]]}]}


def test_une_terrasse_n_a_que_ses_garde_corps():
    g3, preparer = _modules_carte()
    sans, linteaux_sans = g3.murs([INTERIEUR], [], 2.5)
    avec, linteaux = g3.murs([INTERIEUR, TERRASSE], [], 2.5)
    assert linteaux == linteaux_sans and all(b in avec for b in sans)
    ajoutes = [b for b in avec if b not in sans]
    assert sorted(b[5] for b in ajoutes) == [1.0, 1.1]  # hauteur par défaut, puis hauteur donnée
    assert all(b[4] == 0.0 for b in ajoutes)
    assert preparer.plinthes([TERRASSE], []) == []


def test_un_garde_corps_ne_depasse_pas_le_plafond():
    g3, _ = _modules_carte()
    haut = dict(TERRASSE, garde_corps=[{"segment": [[6, 0], [6, 3]], "hauteur": 9}])
    assert [b[5] for b in g3.murs([haut], [], 2.5)[0]] == [2.5]


def test_formes_ajoutees_avec_la_terrasse():
    _, preparer = _modules_carte()
    assert preparer.forme_de({"id": "etagere_salon"})[0] == "etagere"
    assert preparer.forme_de({"id": "baignoire"})[0] == "baignoire"
    assert preparer.forme_de({"id": "wc"})[0] == "wc"
