"""Démarrage de l'assistant vocal sur une petite machine : réglages vers variables, puis serveur.

Deux cas, distingués par SUPERVISOR_TOKEN, que seul le superviseur de Home Assistant donne :
- appli Home Assistant : les réglages (clé Anthropic, jeton des satellites, essai) viennent des options de l'appli ;
- conteneur seul (0.64.0, Home Assistant installé en conteneur, sans superviseur) : ils viennent des variables
  d'environnement du conteneur, HA_URL et HA_TOKEN (jeton longue durée) compris. Voir ha-app/conteneur/.
La configuration de la maison (maison.json, dictionnaire) est dans /app/config, remplacée à chaque
déploiement. Les phrases apprises vivent dans /data, qui survit aux mises à jour."""
import json, os, shutil, sys
from pathlib import Path

# Option de l'appli Home Assistant -> variable lue par le serveur.
VARIABLES = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "satellite_jeton": "SATELLITE_JETON",
    # Transcription en ligne (repli de Speech-to-Phrase), service compatible API OpenAI.
    "stt_api_cle": "STT_API_CLE",
    "stt_api_url": "STT_API_URL",
    "stt_api_modele": "STT_API_MODELE",
    "stt_api_nom": "STT_API_NOM",
    # 0.53.0 : fournisseurs optionnels, vides par défaut (sans valeur, la fonction n'existe pas).
    # Relais santé (jeton de sante-api, l'hôte de HA doit être sur le tailnet) et IA locale d'un PC (/v1).
    "sante_jeton": "SANTE_JETON",
    "llm_local_url": "LLM_LOCAL_URL",
}
# Une valeur vide vaut valeur par défaut ou fonction absente.
RETIRER_SI_VIDE = ("HA_URL", "STT_API_URL", "STT_API_MODELE", "SANTE_JETON", "LLM_LOCAL_URL")


def sous_superviseur(env):
    return bool(env.get("SUPERVISOR_TOKEN"))


def lire_options(env, chemin="/data/options.json"):
    """Options de l'appli Home Assistant, ou les mêmes clés lues dans les variables d'un conteneur seul."""
    if sous_superviseur(env):
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    options = {cle: env.get(nom, "").strip() for cle, nom in VARIABLES.items()}
    options["stt_api_nom"] = options["stt_api_nom"] or "API"
    options["essai"] = env.get("JARVIS_ESSAI", "").strip() == "1"
    return options


def preparer(env, options):
    """Écrit dans [env] les variables lues par le serveur."""
    port_web = env.get("JARVIS_PORT_WEB", "").strip()
    env.update({
        "JARVIS_PROFIL": "ha",
        "JARVIS_DONNEES": "/data",
        # 0.58.4 : pas de client web dans l'appli. Aucun chemin n'y mène (port non publié) et client_web.hote vise le serveur que
        # Tailscale Serve publie : un code ouvert dans ce processus y serait refusé.
        "JARVIS_PORT_WEB": "0",
        # Configuration de la maison (maison.json, commandes.yaml), copiée par deployer.sh à chaque déploiement.
        "ASSISTANT_VOCAL_CONFIG": "/app/config",
        "LLM_FOURNISSEUR": "claude",
        "VAD_MODELE": "/app/modeles/silero_vad.onnx",
    })
    env.update({nom: options.get(cle, "API" if cle == "stt_api_nom" else "") or "" for cle, nom in VARIABLES.items()})
    if sous_superviseur(env):
        env.update({
            # Page d'administration (Ingress) : port interne égal à ingress_port de config.yaml, non publié.
            "JARVIS_ADMIN_PORT": "8099",
            "HA_URL": "http://supervisor/core",
            "HA_TOKEN": env["SUPERVISOR_TOKEN"],
            # 0.17.0 : ?jeton= dans l'adresse, sur le port en clair, permis tant que l'option est cochée.
            "JARVIS_ANCIEN_ACCES": "1" if options.get("ancien_acces", True) else "0",
        })
    else:
        # Conteneur seul : HA_URL (sinon reseau.ha_url) et HA_TOKEN restent ceux du conteneur. Pas de page
        # d'administration : elle ne fait confiance qu'au relais du superviseur. Ancien accès fermé.
        env.pop("JARVIS_ADMIN_PORT", None)
        # Client web (0.65.0), coupé par défaut. Il écoute sur toutes les adresses du conteneur, compose.yaml ne le publie
        # que sur la boucle locale de la machine.
        if port_web.isdigit() and int(port_web) > 0:
            env["JARVIS_PORT_WEB"] = port_web
            env["JARVIS_ADRESSE_WEB"] = "0.0.0.0"
        env["JARVIS_ANCIEN_ACCES"] = "0"
    for nom in RETIRER_SI_VIDE:
        if not env.get(nom):
            env.pop(nom, None)


def nom_assistant(chemin="/app/config/maison.json"):
    """Nom affiché de l'assistant (section assistant de maison.json), même règle que maison.NOM_ASSISTANT."""
    try:
        section = json.loads(Path(chemin).read_text(encoding="utf-8")).get("assistant")
        nom = section.get("nom") if isinstance(section, dict) else None
        return (nom.strip() if isinstance(nom, str) else "") or "Assistant"
    except (OSError, ValueError, AttributeError):
        return "Assistant"


def proprietaire(chemin="/app/config/maison.json"):
    """Nom du propriétaire (maison.json), donné au premier navigateur associé."""
    try:
        section = json.loads(Path(chemin).read_text(encoding="utf-8")).get("proprietaire")
        nom = section.get("nom") if isinstance(section, dict) else None
        return (nom.strip() if isinstance(nom, str) else "") or "Propriétaire"
    except (OSError, ValueError, AttributeError):
        return "Propriétaire"


def arguments(env, options, nom):
    """Arguments du serveur. Conteneur seul avec client web : pas de page d'administration, le premier propriétaire
    s'associe donc par le code écrit dans le dossier de données (sans effet dès qu'un propriétaire existe)."""
    suite = ["--essai"] if options.get("essai") else []
    if not sous_superviseur(env) and env.get("JARVIS_PORT_WEB", "0") != "0":
        suite += ["--amorcer-proprietaire", nom]
    return suite


def bilan(env, options):
    """Ligne de démarrage : ce qui est réglé, jamais une valeur."""
    return (f"clé Anthropic {'présente' if options.get('anthropic_api_key') else 'ABSENTE'}, "
            f"jeton satellites {'présent' if len(options.get('satellite_jeton') or '') >= 16 else 'ABSENT'}, "
            f"accès à Home Assistant {'présent' if env.get('HA_TOKEN') else 'ABSENT'}, "
            f"transcription en ligne {'configurée' if len(options.get('stt_api_cle') or '') > 10 else 'non configurée'}, "
            f"relais santé {'configuré' if options.get('sante_jeton') else 'non configuré'}, "
            f"IA locale du PC {'configurée' if options.get('llm_local_url') else 'non configurée'}")


def main():
    options = lire_options(os.environ)
    preparer(os.environ, options)
    # commandes.yaml est lu dans /app/config, la configuration déployée (plus de copie dans /data depuis la
    # 0.23.1). Les phrases apprises restent propres à ce serveur : copiées seulement au premier démarrage.
    if not os.path.exists("/data/commandes_apprises.yaml") and os.path.exists("/app/commandes_apprises.yaml"):
        shutil.copy("/app/commandes_apprises.yaml", "/data/commandes_apprises.yaml")
    print(f"{nom_assistant()} : {bilan(os.environ, options)}", flush=True)
    os.execv(sys.executable, [sys.executable, "/app/serveur_satellite.py"] + arguments(os.environ, options, proprietaire()))


if __name__ == "__main__":
    main()
