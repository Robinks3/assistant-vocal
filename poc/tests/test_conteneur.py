"""Conteneur seul, à côté d'un Home Assistant sans superviseur (0.64.0)."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

RACINE = Path(__file__).resolve().parents[2]
CONTENEUR = RACINE / "ha-app" / "conteneur"


def _charger(chemin, nom):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


D = _charger(RACINE / "ha-app" / "jarvis" / "app" / "demarrage.py", "demarrage_teste")
L = _charger(CONTENEUR / "lancer-phrases.py", "lancer_phrases_teste")


def test_conteneur_seul_lit_les_variables_et_ferme_l_ancien_acces():
    env = {"HA_URL": "http://maison:8123", "HA_TOKEN": "jeton-ha", "ANTHROPIC_API_KEY": " cle ",
           "SATELLITE_JETON": "s" * 20, "JARVIS_ADMIN_PORT": "8099", "JARVIS_ANCIEN_ACCES": "1"}
    options = D.lire_options(env)
    D.preparer(env, options)
    assert (env["HA_URL"], env["HA_TOKEN"]) == ("http://maison:8123", "jeton-ha")
    assert env["ANTHROPIC_API_KEY"] == "cle"
    assert env["JARVIS_ANCIEN_ACCES"] == "0" and "JARVIS_ADMIN_PORT" not in env
    assert env["JARVIS_PORT_WEB"] == "0" and options["essai"] is False


def test_sous_superviseur_rien_ne_change(tmp_path):
    fichier = tmp_path / "options.json"
    fichier.write_text(json.dumps({"anthropic_api_key": "cle", "satellite_jeton": "s" * 20}), encoding="utf-8")
    env = {"SUPERVISOR_TOKEN": "sup", "HA_TOKEN": "autre"}
    D.preparer(env, D.lire_options(env, fichier))
    assert env["HA_URL"] == "http://supervisor/core" and env["HA_TOKEN"] == "sup"
    assert env["JARVIS_ADMIN_PORT"] == "8099" and env["JARVIS_ANCIEN_ACCES"] == "1"
    assert env["STT_API_NOM"] == "API" and "SANTE_JETON" not in env


def test_client_web_coupe_sauf_demande_en_conteneur_seul():
    for valeur in ("", "0", "abc", "-1"):
        env = {"JARVIS_PORT_WEB": valeur}
        D.preparer(env, D.lire_options(env))
        assert env["JARVIS_PORT_WEB"] == "0" and "JARVIS_ADRESSE_WEB" not in env
        assert D.arguments(env, {}, "Sacha") == []
    env = {"JARVIS_PORT_WEB": "8767"}
    D.preparer(env, D.lire_options(env))
    assert (env["JARVIS_PORT_WEB"], env["JARVIS_ADRESSE_WEB"]) == ("8767", "0.0.0.0")
    assert D.arguments(env, {}, "Sacha") == ["--amorcer-proprietaire", "Sacha"]
    env = {"SUPERVISOR_TOKEN": "s", "JARVIS_PORT_WEB": "8767"}
    D.preparer(env, {})
    assert env["JARVIS_PORT_WEB"] == "0" and D.arguments(env, {}, "Sacha") == []


def test_le_bilan_ne_montre_aucune_valeur():
    env = {"HA_TOKEN": "secret-ha", "ANTHROPIC_API_KEY": "secret-cle", "SATELLITE_JETON": "secret-satellite-long"}
    ligne = D.bilan(env, D.lire_options(env))
    assert "secret" not in ligne and "ABSENT" not in ligne


def test_phrases_exige_un_jeton():
    with pytest.raises(SystemExit):
        L.arguments({"HA_WEBSOCKET": "ws://x"})
    assert "jeton" in L.arguments({"HA_TOKEN": " jeton ", "HA_WEBSOCKET": "ws://x"})


def test_compose_ne_publie_que_le_port_chiffre_et_cloisonne_les_cles():
    services = yaml.safe_load((CONTENEUR / "compose.yaml").read_text(encoding="utf-8"))["services"]
    assert [p for s in services.values() for p in s.get("ports", [])] == [
        "8766:8766", "127.0.0.1:${PORT_WEB:-8767}:${PORT_WEB:-8767}", "${HTTPS_PUBLIE:-127.0.0.1:8443}:8443"]
    assert "secrets.env" not in services["phrases"]["env_file"] and "env_file" not in services["piper"]
    alias = {a for s in services.values() for a in ((s.get("networks") or {}).get("default") or {}).get("aliases", [])}
    serveur = (RACINE / "poc" / "serveur_satellite.py").read_text(encoding="utf-8")
    assert alias == {"core-piper", "core-speech-to-phrase"} and all(f'"{a}:' in serveur for a in alias)


def test_versions_synchronisees():
    manifeste = yaml.safe_load((RACINE / "ha-app" / "jarvis" / "config.yaml").read_text(encoding="utf-8"))["version"]
    code = re.search(r'^VERSION\s*=\s*"([^"]+)"', (RACINE / "poc" / "assistant.py").read_text(encoding="utf-8"), re.M)
    assert code and str(manifeste) == code.group(1)


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="bash requis")
def test_assemblage_dans_un_dossier(tmp_path):
    if not (RACINE / "poc" / "modeles" / "silero_vad.onnx").exists():
        pytest.skip("modèle Silero absent")
    env = {**os.environ, "ASSISTANT_VOCAL_CONFIG": str(RACINE / "config-exemple")}
    cible = tmp_path / "image"
    commande = ["bash", str(RACINE / "ha-app" / "deployer.sh"), "--dossier", str(cible)]
    subprocess.run(commande, check=True, env=env, capture_output=True)
    assert (cible / "Dockerfile").exists() and (cible / "app" / "config" / "maison.json").exists()
    assert not (cible / "app" / "commandes_apprises.yaml").exists()
    assert subprocess.run(commande, env=env, capture_output=True).returncode != 0  # dossier déjà plein
