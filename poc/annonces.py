"""Annonces venues de Home Assistant (0.63.0) : une automatisation émet un événement, l'assistant le dit et l'affiche.

Dans une automatisation de Home Assistant :
  - event: assistant_vocal_annonce
    event_data:
      titre: "Sèche-linge"            facultatif
      texte: "Le sèche-linge a fini."  1 à 200 caractères, dit à voix haute
      reserve: true                    facultatif : seulement les appareils administrateurs

Le serveur s'abonne à cet événement par l'API WebSocket de Home Assistant (dans l'appli HA, par le superviseur) :
aucun port de plus n'est ouvert, et seul Home Assistant peut faire parler l'assistant. Une annonce n'est jamais
comprise comme une commande et ne passe par aucun LLM.

Section annonces de maison.json, facultative (absente ou sans "actives": true, rien n'est écouté) :
  {"actives": true, "silence": {"debut": "22:00", "fin": "08:00"}}
Pendant le silence, l'annonce est affichée sans être dite, jusqu'à une heure après sa fin.

Message envoyé aux appareils : {"etat": "annonce", "id", "titre", "texte", "heure", "voix", "duree_s"}
"""
import asyncio, json, re, uuid
from datetime import timedelta

import acces
import maison

EVENEMENT = "assistant_vocal_annonce"
TEXTE_MAX = 200
TITRE_MAX = 60
AFFICHAGE_S = 3600  # durée d'affichage d'une annonce dite, et marge après la fin du silence
ATTENTES_S = (2, 5, 15, 30, 60)  # avant chaque nouvel essai de connexion à Home Assistant


def section():
    s = maison.CONFIG.get("annonces")
    return s if isinstance(s, dict) else {}


def actives(conf=None):
    return (section() if conf is None else conf).get("actives") is True


def _minutes(heure):
    """Minutes depuis minuit de « HH:MM », None si la forme est fausse."""
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", heure.strip()) if isinstance(heure, str) else None
    return int(m[1]) * 60 + int(m[2]) if m else None


def fin_du_silence(maintenant, conf):
    """Instant où le silence en cours finit, None hors du silence. La plage peut passer minuit. Une plage mal écrite
    ou de longueur nulle ne fait pas de silence."""
    silence = conf.get("silence")
    if not isinstance(silence, dict):
        return None
    debut, fin = _minutes(silence.get("debut")), _minutes(silence.get("fin"))
    if debut is None or fin is None or debut == fin:
        return None
    m = maintenant.hour * 60 + maintenant.minute
    if not (debut <= m < fin if debut < fin else m >= debut or m < fin):
        return None
    jour = maintenant + timedelta(days=1) if m >= fin else maintenant
    return jour.replace(hour=fin // 60, minute=fin % 60, second=0, microsecond=0)


def _propre(valeur, maxi):
    """Texte sur une ligne, sans caractère de contrôle, coupé à [maxi]. Vide si ce n'est pas du texte."""
    if not isinstance(valeur, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in valeur).split())[:maxi].strip()


def preparer(donnees, maintenant, conf):
    """(message pour les appareils, réservé aux administrateurs) ou (None, False) si l'événement n'a pas de texte."""
    if not isinstance(donnees, dict):
        return None, False
    texte = _propre(donnees.get("texte"), TEXTE_MAX)
    if not texte:
        return None, False
    fin = fin_du_silence(maintenant, conf)
    duree = AFFICHAGE_S + (int((fin - maintenant).total_seconds()) if fin else 0)
    return {"etat": "annonce", "id": uuid.uuid4().hex, "titre": _propre(donnees.get("titre"), TITRE_MAX),
            "texte": texte, "heure": maintenant.strftime("%H:%M"), "voix": fin is None,
            "duree_s": duree}, donnees.get("reserve") is True


async def annoncer(moteur, donnees, maintenant=None):
    """Envoie une annonce aux appareils connectés, jamais à un invité. Renvoie le nombre d'appareils servis."""
    message, reserve = preparer(donnees, maintenant or maison.maintenant(), section())
    if message is None:
        print("annonce ignorée : pas de texte")
        return 0
    servis = 0
    for sat in list(moteur.satellites):
        role = acces.role_effectif(sat.identite, getattr(moteur, "appareils", None))
        if role == "invite" or (reserve and role != "administrateur"):
            continue
        try:
            await sat.envoyer(**message)
            servis += 1
        except Exception:
            pass  # appareil en train de se déconnecter
    # Le texte n'est pas écrit : le journal du serveur ne garde pas ce qui se passe dans la maison.
    print(f"annonce [{len(message['texte'])} caractères] envoyée à {servis} appareil(s), "
          + ("à voix haute" if message["voix"] else "affichée sans voix (silence)"))
    return servis


def adresse_ws(url):
    """Adresse WebSocket de l'API : /core/websocket par le superviseur, /api/websocket en direct."""
    base = re.sub(r"^http", "ws", url.rstrip("/"))
    return base + ("/websocket" if re.match(r"^wss?://supervisor/core$", base) else "/api/websocket")


async def _suivre(ws, jeton, moteur, pret):
    """Authentification, abonnement, puis une annonce par événement, jusqu'à la coupure."""
    async def recevoir():
        return json.loads(await asyncio.wait_for(ws.recv(), 20))

    premier = await recevoir()
    if premier.get("type") == "auth_required":
        await ws.send(json.dumps({"type": "auth", "access_token": jeton}))
        premier = await recevoir()
    if premier.get("type") != "auth_ok":
        raise PermissionError("jeton refusé par Home Assistant")
    await ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": EVENEMENT}))
    reponse = await recevoir()
    if not reponse.get("success"):
        raise PermissionError("abonnement refusé par Home Assistant")
    print("annonces de Home Assistant : à l'écoute")
    pret()
    async for brut in ws:
        msg = json.loads(brut)
        evenement = msg.get("event") if msg.get("type") == "event" else None
        if isinstance(evenement, dict):
            await annoncer(moteur, evenement.get("data"))


async def ecouter(moteur, url, jeton, connecter=None):
    """Tâche de fond : reste abonnée à Home Assistant, se reconnecte seule après une coupure ou un redémarrage."""
    if connecter is None:
        import websockets
        connecter = lambda adresse: websockets.connect(adresse, max_size=2 ** 20, open_timeout=15)
    essais, derniere = 0, None

    def pret():
        nonlocal essais, derniere
        essais, derniere = 0, None

    while True:
        cause = "connexion fermée"
        try:
            async with connecter(adresse_ws(url)) as ws:
                await _suivre(ws, jeton, moteur, pret)
        except Exception as e:
            cause = str(e) if isinstance(e, PermissionError) else e.__class__.__name__
        if cause != derniere:  # une seule ligne par panne, pas une par essai
            print(f"annonces de Home Assistant : {cause}, nouvel essai automatique")
            derniere = cause
        await asyncio.sleep(ATTENTES_S[min(essais, len(ATTENTES_S) - 1)])
        essais += 1
