"""Serveur HTTP du client web pour téléphone (lots S-W1a et S-W1b).

Brique : la bibliothèque websockets, qui sert déjà l'administration (administration.py). Les requêtes HTTP sont
traitées dans process_request, avant toute poignée de main. Aucun framework, aucune dépendance de plus, et le
WebSocket du client (S-W2) se branche sur le même port.

Ce que ce module garantit :
- Il écoute sur 127.0.0.1:8767 par défaut. Tailscale Serve (lot S-W7) est seul à le joindre depuis le tailnet. Sans
  Serve, personne d'autre que la machine ne l'atteint. Le port 8767 est réglable (--port-web, JARVIS_PORT_WEB, 0
  pour le couper), l'adresse aussi (--adresse-web, JARVIS_ADRESSE_WEB).
- Host exact : la boucle locale sur le port d'écoute, ou le nom de domaine de Serve lu dans client_web.hote de
  maison.json. Origin exacte quand elle est présente (jamais « null »). Un navigateur n'envoie pas Origin sur une
  navigation GET du même site, donc son absence passe pour les fichiers de la coquille. Elle est refusée pour une
  ouverture de WebSocket. Tout refus est un 403 sans détail.
- Cookie de session __Host-session (Secure, HttpOnly, SameSite=Strict, Path=/). Le jeton fait 256 bits, le serveur
  n'en garde que l'empreinte SHA-256, comparée à temps constant. Une session expire (glissante, avec un plafond), se
  révoque et survit à un redémarrage (sessions_web.json ne contient que des empreintes). Un cookie absent, forgé,
  expiré ou révoqué reçoit le même 401.
- Sans cookie valide, seuls répondent l'accueil public de la coquille (page, feuille de style, scripts, manifeste,
  icônes, polices), la page /appairage et ses deux routes : le WebSocket /ws/appairage (le code à 6 chiffres) et
  /appairage/fin (le ticket à usage unique contre le cookie). Le reste exige une session.
- Appairage (S-W1b) : les échanges WebAuthn passent par un WebSocket du même site, car process_request ne voit que
  les en-têtes, jamais un corps POST. Seule une réponse HTTP peut poser un cookie : le ticket de fin d'appairage est
  donc échangé par un GET avec l'en-tête X-Ticket (un site tiers ne peut pas l'ajouter sans préambule CORS, et aucun
  préambule n'est servi). Le coeur de l'appairage est dans appairage_web.py, le module WebAuthn dans webauthn.py.
- Les en-têtes de sécurité de la note de conception (section 4.7) sont posés sur toutes les réponses, refus compris.
  Seule exception, voulue : /vue3d (S-W4b), la maquette 3D, qui remplace la politique de contenu par la sienne
  (empreintes de ses blocs en ligne, aucun réseau, cadrable par l'écran Maison seulement) et vit dans une iframe sans
  allow-same-origin.
- Le journal ne reçoit que l'adresse et une cause courte d'une liste fermée : jamais un cookie, un jeton, un
  en-tête complet ni le chemin demandé.

Derrière Tailscale Serve, toutes les connexions arrivent de 127.0.0.1 : il n'y a donc pas de limite de fréquence par
adresse ici. Les barrières contre les essais répétés sont celles de l'appairage (appairage_web.py), par ouverture, et
une limite de messages par connexion pour les propriétaires connectés.
"""
import asyncio
import base64
import hashlib
import hmac
import html
import ipaddress
import itertools
import json
import os
import re
import secrets
import ssl
import time
from collections import deque
from http import HTTPStatus
from pathlib import Path

import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

import acces
import appairage_web as AW
import demande_web
import journal_web
import maison
import maison_web
import meteo_web
import routines_web

DOSSIER = Path(__file__).parent / "web"
ADRESSE_DEFAUT = "127.0.0.1"
ADRESSE_RESEAU = "0.0.0.0"   # écoute chiffrée du réseau local (client_web.https), dans le conteneur
PORT_DEFAUT = 8767
NOM_COOKIE = "__Host-session"
VERSION_CLIENT = "0.15.0"
SESSION_JOURS_DEFAUT = 30
SESSION_PLAFOND_JOURS = 90
INVITE_JOURS_DEFAUT = 7

# Table fermée des fichiers de la coquille : chemin demandé -> (fichier du dossier web/, type, Cache-Control).
# Tout autre chemin n'existe pas. Le dossier n'est jamais parcouru, « .. » ne mène donc nulle part.
_NO_CACHE = "no-cache"
_LONG = "public, max-age=604800"
_JS = "text/javascript; charset=utf-8"
_HTML = "text/html; charset=utf-8"
FICHIERS = {
    "/": ("index.html", _HTML, _NO_CACHE),
    "/app.css": ("app.css", "text/css; charset=utf-8", _NO_CACHE),
    "/app.js": ("app.js", _JS, _NO_CACHE),
    "/client.js": ("client.js", _JS, _NO_CACHE),
    "/appairage": ("appairage.html", _HTML, _NO_CACHE),
    "/appairage.js": ("appairage.js", _JS, _NO_CACHE),
    # Page de repli du service worker (S-W9) quand le serveur ne répond pas : aucune donnée, aucune session.
    "/hors-ligne": ("hors-ligne.html", _HTML, _NO_CACHE),
    "/icones/icone-192.png": ("icones/icone-192.png", "image/png", _LONG),
    "/icones/icone-512.png": ("icones/icone-512.png", "image/png", _LONG),
    "/icones/icone-masquable-512.png": ("icones/icone-masquable-512.png", "image/png", _LONG),
    "/icones/apple-touch-icon.png": ("icones/apple-touch-icon.png", "image/png", _LONG),
    "/polices/instrument_sans_400.woff2": ("polices/instrument_sans_400.woff2", "font/woff2", _LONG),
    "/polices/instrument_sans_500.woff2": ("polices/instrument_sans_500.woff2", "font/woff2", _LONG),
    "/polices/big_shoulders_display_300.woff2": ("polices/big_shoulders_display_300.woff2", "font/woff2", _LONG),
}

# Pages qui exigent une session (sinon 303 vers /appairage) : chemin -> (fichier, scripts liés, propriétaire exigé).
# Leurs scripts sont servis comme les autres, mais seulement avec une session.
PAGES_PROTEGEES = {
    "/associer": ("associer.html", True),
    "/reglages": ("reglages.html", False),
    "/journal": ("journal.html", False),
    "/vie-privee": ("vie-privee.html", False),
    "/demander": ("demander.html", False),
    "/maison": ("maison.html", False),
    "/meteo": ("meteo.html", False),
    "/routines": ("routines.html", False),
    # L'orbe de la barre du bas : la page Demander qui ouvre le micro dès son chargement.
    "/ecouter": ("demander.html", False),
}
SCRIPTS_PROTEGES = {
    "/associer.js": ("associer.js", True),
    "/reglages.js": ("reglages.js", False),
    "/journal.js": ("journal.js", False),
    "/vie-privee.js": ("vie-privee.js", False),
    "/demander.js": ("demander.js", False),
    "/maison.js": ("maison.js", False),
    "/meteo.js": ("meteo.js", False),
    "/routines.js": ("routines.js", False),
}
MAX_APPAIRAGES_WS = 8        # navigateurs en train de saisir un code, en même temps
INACTIF_APPAIRAGE_S = 130    # un navigateur qui ne dit rien est lâché après un peu plus de 2 minutes
LIMITE_MESSAGES = (30, 10)   # messages d'un propriétaire connecté : 30 par 10 secondes
SAUVEGARDE_SESSIONS_S = 600  # l'expiration glissante n'est réécrite qu'au plus toutes les 10 minutes
ENTRETIEN_S = 60
ETAPES_DIRECT = ("entendu",)  # étapes poussées en direct : les autres arrivent avec l'entrée écrite
FERMETURE_REVOQUE = 4001     # code de fermeture d'un WebSocket dont l'appareil vient d'être retiré
# Messages ouverts à tout rôle : le reste est réservé au propriétaire. Le journal et la vie privée ne montrent que ce
# que journal_web.projeter laisse voir, defi et preuve n'acceptent hors propriétaire que les actions personnelles.
# Les demandes (S-W3) sont ouvertes à tout rôle, bornées par les quotas de demande_web.py et par la même chaîne de
# contrôle que les demandes des autres appareils. L'écran Maison (S-W4a) l'est aussi : la liste des pièces et des
# entités de chaque rôle est filtrée par maison_web.py, jamais par ce tableau. Il en va de même de l'historique de l'air
# (S-W4b), que maison_web.py réserve aux rôles qui ont les mesures. L'écran Météo et mer (S-W5) aussi : meteo_web.py
# ne répond qu'aux rôles qui ont le droit (client_web.meteo.roles) et ne laisse partir aucune coordonnée. Les routines
# (S-W6) aussi : routines_web.py applique acces.TYPES_PAR_ROLE (couper et supprimer pour l'administrateur et l'habitant,
# exporter pour l'administrateur seulement) et le moteur filtre la liste par la personne tirée de la session.
MESSAGES_TOUT_ROLE = frozenset({"moi", "abonner_journal", "desabonner_journal", "journal_page", "vie_privee",
                                "defi", "preuve", "demande_texte", "demande_voix", "etats", "regler", "air_historique", "meteo"}
                               | routines_web.GENRES)

# Invité du Wi-Fi (0.69.0) : un navigateur sans session qui arrive d'un réseau de client_web.wifi_invites, sur l'écoute
# chiffrée du réseau local, est servi comme un appareil invité partagé, sans appairage. Il ne garde rien : ni journal,
# ni routines, ni vie privée, ni gestion des appareils. Son identifiant n'est pas hexadécimal, il ne peut donc pas
# rencontrer celui d'un appareil appairé (secrets.token_hex).
IDENTITE_WIFI = "web:wifi"
APPAREIL_WIFI = {"id": "wifi", "nom": "Invité du Wi-Fi", "role": "invite", "cree": 0, "dernier": None, "expire": None}
PAGES_WIFI = frozenset({"/maison", "/meteo", "/demander", "/ecouter"})
ONGLETS_WIFI = frozenset({"accueil", "demander", "maison", "meteo"})
MESSAGES_WIFI = frozenset({"moi", "demande_texte", "demande_voix", "etats", "regler", "air_historique", "meteo"})

# Politique de contenu de la note 4.7, avec frame-ancestors 'none' (aucune page ne s'encadre dans un autre site).
CSP = ("default-src 'self'; connect-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
       "object-src 'none'; worker-src 'self'; manifest-src 'self'; media-src 'self' blob:; frame-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; require-trusted-types-for 'script'")

# Vue 3D de l'écran Maison (S-W4b) : la page est générée hors du serveur (carte/3d/generer_3d.py) et déposée dans le
# dossier de configuration. Elle vit dans une iframe sandbox sans allow-same-origin, donc dans une origine opaque, et
# n'a droit qu'à sa propre CSP : chaque script et chaque style en ligne est autorisé par son empreinte SHA-256, rien
# d'autre (ni réseau, ni cadre, ni formulaire, ni worker). Le texte de la page est celui du fichier, empreintes
# recalculées si le fichier change.
FICHIER_3D = "genere/android/maison3d/vue3d.html"
# Données du rendu réaliste (0.67.0), à côté de la page : la page Maison les télécharge et les passe à l'iframe. Servies
# comme du texte, jamais comme un script. Le nom est strict, il ne peut pas sortir du dossier. Gardées par le navigateur
# seul (private) : l'adresse porte l'empreinte de la cuisson, et retirer un appareil vide son cache.
_MORCEAU_3D = re.compile(r"/vue3d/realiste/([a-z_]{1,40}\.[0-9]{1,2}\.js)")
_CACHE_3D = "private, max-age=2592000, immutable"
_BLOCS_EN_LIGNE = re.compile(r"<(script|style)\b([^>]*)>(.*?)</\1\s*>", re.S | re.I)

# Barre d'onglets du bas (maquette docs/maquettes/client-web/accueil.html) : Accueil, Journal, l'orbe du micro au
# centre, Maison, Météo. Une page la demande par le modèle {{onglets:CLE}}, ou {{onglets-cache:CLE}} pour qu'elle
# naisse masquée (l'accueil ne la montre qu'une fois la session vérifiée). CLE est l'onglet allumé, « aucun » pour
# Réglages et Vie privée. L'orbe ouvre /ecouter, sauf sur la page Demander où demander.js le relie au micro.
ONGLETS = (("accueil", "/", "Accueil"), ("journal", "/journal", "Journal"), ("demander", "/ecouter", "Demander"),
           ("maison", "/maison", "Maison"), ("meteo", "/meteo", "Météo"))
_ICONES_ONGLETS = {
    "accueil": '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v9.5h13V10"/>',
    "journal": '<rect x="5" y="3.5" width="14" height="17" rx="2.5"/><path d="M8.5 8.5h7M8.5 12h7M8.5 15.5h4"/>',
    "demander": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>',
    "maison": '<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/>',
    "meteo": '<path d="M7.5 17.5a4 4 0 0 1-.4-7.98A5.5 5.5 0 0 1 17.7 9.9a3.8 3.8 0 0 1-.7 7.6z"/>'
             '<path d="M9 20.5l.8-2M13 20.5l.8-2"/>',
}
_MODELE_ONGLETS = re.compile(r"\{\{onglets(-cache)?:(\w+)\}\}")


def barre_onglets(actif, nom_assistant, cache=False, wifi=False):
    """Le HTML de la barre du bas, onglet `actif` allumé. Seul le nom de l'assistant vient de l'extérieur : échappé.
    wifi : la barre de l'invité du Wi-Fi, sans le journal."""
    morceaux = []
    for cle, lien, libelle in ONGLETS:
        if wifi and cle not in ONGLETS_WIFI:
            continue
        icone = ('<svg class="i" aria-hidden="true" focusable="false" viewBox="0 0 24 24">'
                 + _ICONES_ONGLETS[cle] + "</svg>")
        courant = ' aria-current="page"' if cle == actif else ""
        if cle == "demander":
            cible = "/demander" if actif == "demander" else lien
            etiquette = html.escape(f"Demander à {nom_assistant}", quote=True)
            morceaux.append(f'<a id="onglet-micro" class="onglet onglet--orbe" href="{cible}"{courant} '
                            f'aria-label="{etiquette}"><span class="orbe">{icone}</span><span>{libelle}</span></a>')
        else:
            morceaux.append(f'<a class="onglet" href="{lien}"{courant}>{icone}<span>{libelle}</span></a>')
    masque = " hidden" if cache else ""
    return (f'<nav id="onglets" class="onglets" aria-label="Navigation principale"{masque}>'
            '<span class="onglets-filet" aria-hidden="true"></span>' + "".join(morceaux) + "</nav>")


def empreintes_en_ligne(texte):
    """(empreintes des scripts, empreintes des styles) en ligne de la page, au format des sources de CSP. Un script
    avec src n'est pas en ligne : il n'est pas compté, donc la CSP le refuserait."""
    scripts, styles = [], []
    for balise, attributs, contenu in _BLOCS_EN_LIGNE.findall(texte):
        if balise.lower() == "script" and re.search(r"\bsrc\s*=", attributs, re.I):
            continue
        h = "'sha256-" + base64.b64encode(hashlib.sha256(contenu.encode("utf-8")).digest()).decode("ascii") + "'"
        (scripts if balise.lower() == "script" else styles).append(h)
    return scripts, styles


def csp_vue3d(texte):
    """CSP de vue3d.html : empreintes seulement, aucune source réseau, cadrable par la seule page Maison."""
    scripts, styles = empreintes_en_ligne(texte)
    return ("default-src 'none'; script-src " + " ".join(scripts or ["'none'"])
            + "; style-src " + " ".join(styles or ["'none'"])
            + "; img-src data: blob:; connect-src 'none'; font-src 'none'; media-src 'none'; object-src 'none'; "
              "worker-src 'none'; frame-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; "
              "sandbox allow-scripts; require-trusted-types-for 'script'")


# Taille des messages WebSocket. Tout message fait au plus TAILLE_MESSAGE, sauf demande_voix (un enregistrement de 20 s
# en base64, environ 853 Ko) qui peut aller jusqu'à TAILLE_MESSAGE_VOIX. La limite du protocole est la seconde, la
# première est appliquée par chaque boucle sur tout autre message.
TAILLE_MESSAGE = 2 ** 16
TAILLE_MESSAGE_VOIX = 2 ** 20
CODE_TROP_GROS = 1009

# En-têtes de toutes les réponses. Permissions-Policy ne laisse que le microphone, et à la page elle-même (S-W3,
# écran Demander). Caméra, position, capteurs, paiement et USB restent fermés.
ENTETES_SECURITE = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
                          "microphone=(self), payment=(), usb=()",
    "Strict-Transport-Security": "max-age=31536000",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}

# Causes de refus consignées au journal : liste fermée, pour ne jamais y écrire une donnée venue du client.
CAUSES = frozenset({"hôte refusé", "origine refusée", "origine absente", "cookie absent", "cookie illisible",
                    "cookie inconnu", "cookie expiré", "cookie révoqué", "chemin protégé sans session",
                    "ticket refusé", "trop de connexions", "appareil inconnu", "confirmation absente",
                    "droit insuffisant", "chemin inconnu"})

_JETON = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_EMPREINTE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_SEMVER = re.compile(r"\d+\.\d+\.\d+")

# Causes qui disent qu'une session a été retirée (S-W9) : la réponse demande en plus au navigateur de vider le cache et
# le stockage de l'origine, ce qui désinscrit aussi le service worker. Les cookies n'y sont pas : effacer les cookies
# par Clear-Site-Data touche tout le domaine enregistrable, au-delà de cette origine.
CAUSES_REVOCATION = frozenset({"cookie révoqué", "appareil inconnu"})


def purge_si_revoque(cause):
    return {"Clear-Site-Data": '"cache", "storage"'} if cause in CAUSES_REVOCATION else {}


def journaliser(texte):
    """Une ligne dans la sortie du serveur. Remplaçable par les tests."""
    print(texte)


def refus_journal(ip, cause):
    assert cause in CAUSES
    journaliser(f"serveur web : refus depuis {str(ip).split('%')[0] or 'adresse inconnue'} ({cause})")


class Sessions:
    """Sessions du client web. Seule l'empreinte SHA-256 du jeton est gardée, jamais le jeton.

    La durée est glissante (chaque usage la prolonge) avec un plafond absolu. Une session révoquée reste connue
    jusqu'à son expiration, pour que son rejeu soit refusé avec sa vraie cause. Avec un fichier, les sessions
    survivent à un redémarrage : création, révocation et purge sont écrites tout de suite, la prolongation glissante
    au plus toutes les 10 minutes."""

    def __init__(self, duree_s=SESSION_JOURS_DEFAUT * 86400, plafond_s=SESSION_PLAFOND_JOURS * 86400, horloge=time.time,
                 fichier=None):
        self.duree_s = int(duree_s)
        self.plafond_s = max(int(plafond_s), self.duree_s)
        self.horloge = horloge
        self.fichier = Path(fichier) if fichier else None
        self._sessions = {}  # empreinte -> {identite, cree, expire, plafond, revoquee}
        self._derniere_ecriture = horloge()
        self._charger()

    def _charger(self):
        if not self.fichier:
            return
        try:
            brut = json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(brut, dict) or not isinstance(brut.get("sessions"), dict):
            return
        maintenant = self.horloge()
        for empreinte, s in brut["sessions"].items():
            if not (isinstance(empreinte, str) and _EMPREINTE.match(empreinte) and isinstance(s, dict)
                    and isinstance(s.get("identite"), str) and isinstance(s.get("revoquee"), bool)
                    and all(isinstance(s.get(c), (int, float)) and not isinstance(s.get(c), bool)
                            for c in ("cree", "expire", "plafond"))):
                continue
            if maintenant >= s["expire"] or maintenant >= s["plafond"]:
                continue
            self._sessions[empreinte] = {c: s[c] for c in ("identite", "cree", "expire", "plafond", "revoquee")}

    def _sauver(self, force=True):
        if not self.fichier:
            return
        maintenant = self.horloge()
        if not force and maintenant - self._derniere_ecriture < SAUVEGARDE_SESSIONS_S:
            return
        try:
            AW.ecrire_atomique(self.fichier, json.dumps({"version": 1, "sessions": self._sessions},
                                                        ensure_ascii=False).encode("utf-8"))
            self._derniere_ecriture = maintenant
        except OSError:
            journaliser("serveur web : sessions non enregistrées (écriture impossible)")

    def creer(self, identite):
        """Jeton de 256 bits à poser dans le cookie. À ne montrer qu'une fois."""
        jeton = secrets.token_urlsafe(32)
        maintenant = self.horloge()
        self._sessions[acces.empreinte(jeton)] = {
            "identite": identite, "cree": maintenant, "expire": maintenant + self.duree_s,
            "plafond": maintenant + self.plafond_s, "revoquee": False}
        self._sauver()
        return jeton

    def verifier(self, jeton):
        """(session, None) si le jeton est valable, sinon (None, cause). La comparaison des empreintes se fait à temps
        constant, sur toutes les sessions, sans sortie anticipée."""
        presentee = acces.empreinte(jeton)
        trouvee = None
        for connue, session in list(self._sessions.items()):
            if hmac.compare_digest(connue, presentee):
                trouvee = session
        if trouvee is None:
            return None, "cookie inconnu"
        maintenant = self.horloge()
        if trouvee["revoquee"]:
            return None, "cookie révoqué"
        if maintenant >= trouvee["expire"] or maintenant >= trouvee["plafond"]:
            return None, "cookie expiré"
        trouvee["expire"] = min(maintenant + self.duree_s, trouvee["plafond"])
        self._sauver(force=False)
        return trouvee, None

    def revoquer(self, jeton=None, identite=None):
        """Révoque la session de ce jeton, ou toutes celles d'une identité. Renvoie le nombre de sessions touchées."""
        n = 0
        empreinte = acces.empreinte(jeton) if jeton else None
        for connue, session in self._sessions.items():
            if (empreinte and hmac.compare_digest(connue, empreinte)) or (identite and session["identite"] == identite):
                if not session["revoquee"]:
                    session["revoquee"] = True
                    n += 1
        if n:
            self._sauver()
        return n

    def purger(self):
        """Oublie les sessions arrivées au bout de leur durée. Renvoie le nombre de sessions oubliées."""
        maintenant = self.horloge()
        mortes = [e for e, s in self._sessions.items() if maintenant >= s["expire"] or maintenant >= s["plafond"]]
        for e in mortes:
            del self._sessions[e]
        if mortes:
            self._sauver()
        return len(mortes)


def en_tete_cookie(jeton, duree_s=SESSION_JOURS_DEFAUT * 86400):
    """Valeur de Set-Cookie pour une session. __Host- exige Secure, Path=/ et aucun Domain."""
    return f"{NOM_COOKIE}={jeton}; Max-Age={int(duree_s)}; Path=/; Secure; HttpOnly; SameSite=Strict"


def en_tete_cookie_efface():
    return f"{NOM_COOKIE}=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict"


def lire_cookie(entetes):
    """(jeton, None) ou (None, cause). Le jeton doit avoir la forme d'un jeton émis par ce serveur."""
    for brut in entetes.get_all("Cookie") if hasattr(entetes, "get_all") else [entetes.get("Cookie")]:
        for morceau in (brut or "").split(";"):
            nom, _, valeur = morceau.strip().partition("=")
            if nom == NOM_COOKIE:
                valeur = valeur.strip()
                return (valeur, None) if _JETON.match(valeur) else (None, "cookie illisible")
    return None, "cookie absent"


def hote_serve():
    """Nom de domaine de Tailscale Serve (client_web.hote), en minuscules, ou "" s'il n'est pas réglé ou illisible."""
    v = maison.CLIENT_WEB.get("hote")
    if not isinstance(v, str):
        return ""
    v = v.strip().lower().rstrip(".")
    return v if re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", v) else ""


def reseaux_wifi(valeur=None):
    """Réseaux de client_web.wifi_invites dont les navigateurs entrent comme invités sans appairage. Seuls des réseaux
    privés sont retenus : jamais la boucle locale (le tunnel et Tailscale Serve y arrivent), jamais une adresse publique
    ni l'espace partagé 100.64.0.0/10 de Tailscale. Une valeur illisible est ignorée."""
    brut = maison.CLIENT_WEB.get("wifi_invites") if valeur is None else valeur
    sortie = []
    for v in brut if isinstance(brut, list) else []:
        try:
            r = ipaddress.ip_network(str(v).strip(), strict=False)
        except ValueError:
            print(f"client_web.wifi_invites : réseau illisible ignoré ({str(v)[:40]})")
            continue
        if r.is_loopback or not r.is_private or r.prefixlen < (8 if r.version == 4 else 32):
            print(f"client_web.wifi_invites : réseau refusé ({r}), seul un réseau local privé est permis")
            continue
        sortie.append(r)
    return tuple(sortie)


def ecoute_https():
    """(port, certificat, clé) de l'écoute chiffrée du réseau local (client_web.https), chemins relatifs au dossier de
    données, ou None si elle n'est pas réglée."""
    h = maison.CLIENT_WEB.get("https")
    if not isinstance(h, dict):
        return None
    port = maison.entier(h, "port", 0)
    cert, cle = h.get("certificat"), h.get("cle")
    if not (0 < port < 65536 and isinstance(cert, str) and isinstance(cle, str) and cert and cle):
        return None
    return port, cert, cle


class ContexteHttps:
    """Contexte TLS de l'écoute du réseau local. Le certificat renouvelé est relu sans redémarrage : recharger() le
    recharge dans le même contexte quand l'un des deux fichiers a changé, les connexions suivantes en profitent."""

    def __init__(self, certificat, cle):
        self.certificat, self.cle = Path(certificat), Path(cle)
        self.ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
        self._dates = None
        self.recharger()

    def _lire_dates(self):
        return (os.stat(self.certificat).st_mtime_ns, os.stat(self.cle).st_mtime_ns)

    def recharger(self):
        """Vrai si le certificat a été (re)chargé. Une erreur de lecture garde l'ancien certificat, sauf au départ."""
        try:
            dates = self._lire_dates()
            if dates == self._dates:
                return False
            self.ssl.load_cert_chain(self.certificat, self.cle)
        except (OSError, ssl.SSLError) as e:
            if self._dates is None:
                raise
            print(f"Client web : certificat non rechargé ({type(e).__name__}), l'ancien reste en service")
            return False
        self._dates = dates
        return True


def duree_session_s():
    return maison.entier(maison.CLIENT_WEB, "session_jours", SESSION_JOURS_DEFAUT) * 86400


def invite_jours():
    return maison.entier(maison.CLIENT_WEB, "invite_jours", INVITE_JOURS_DEFAUT)


def entetes_json(corps):
    return {"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(corps))}


class Connexion:
    """Un WebSocket ouvert. Tous les envois passent par une chaîne de tâches : l'ordre est gardé même quand l'envoi
    est déclenché depuis du code synchrone (les événements de l'appairage)."""

    def __init__(self, ident, ws, genre, identite=None):
        self.id = ident
        self.ws = ws
        self.genre = genre          # « appairage » ou « client »
        self.identite = identite
        self.abonne_journal = False  # a demandé le journal (abonner_journal) : reçoit les entrées neuves
        self.demande_en_cours = False  # une demande (S-W3) est en train d'être traitée : pas de deuxième en même temps
        self._dernier = None

    def envoyer(self, message, fermer=None):
        """Met le message en file. fermer : None, True (fermeture normale) ou un code de fermeture."""
        precedent = self._dernier
        self._dernier = asyncio.ensure_future(self._envoyer(precedent, message, fermer))

    async def _envoyer(self, precedent, message, fermer):
        if precedent is not None:
            await asyncio.gather(precedent, return_exceptions=True)
        try:
            if message is not None:
                await self.ws.send(json.dumps(message, separators=(",", ":"), ensure_ascii=False))
            if fermer:
                await self.ws.close(1000 if fermer is True else fermer)
        except websockets.ConnectionClosed:
            pass

    async def vider(self):
        if self._dernier is not None:
            await asyncio.gather(self._dernier, return_exceptions=True)


class ServiceWeb:
    """Le traitement d'une requête, sans réseau : (statut, en-têtes, corps) ou None pour laisser passer."""

    def __init__(self, port, version, date, sessions=None, hote=None, nom=None, wifi=None):
        self.port = port
        self.wifi = reseaux_wifi() if wifi is None else tuple(wifi)  # réseaux des invités du Wi-Fi
        self.version = str(version)
        self.date = date
        self.sessions = sessions if sessions is not None else Sessions(duree_session_s())
        self.hote = hote_serve() if hote is None else hote
        self.nom = nom or maison.NOM_ASSISTANT
        self.appairage = None
        self.connexions = {}
        self.sur_ha = lambda message: None
        self.journal_dossier = None   # dossier des fichiers du journal, réglé par brancher_journal
        self.niveaux = None
        self.lisibles = None
        self.nom_appareil_ha = None
        self.demandeur = None         # coroutine (Demande vers dict) posée par le serveur, None : demandes indisponibles
        self.quotas = demande_web.Quotas()
        self.maison = None            # maison_web.Maison posée par le serveur, None : écran Maison indisponible
        self.meteo = None             # meteo_web.Meteo posée par le serveur, None : écran Météo et mer indisponible
        # async f(genre, msg, personne, role, identite) posée par le serveur (moteur des routines), None : écran Routines
        # indisponible
        self.routines = None
        self.fichier_3d = None        # chemin de vue3d.html, None : celui du dossier de configuration (réglé par les tests)
        self._taches = set()          # les demandes en cours : gardées en vie jusqu'à leur réponse
        self._ids = itertools.count(1)
        self._dernier_entretien = time.monotonic()

    # Appairage
    @property
    def rp_id(self):
        return self.hote or "localhost"

    def brancher_appairage(self, fichier, invite_jours=INVITE_JOURS_DEFAUT, horloge=time.time):
        """Crée l'appairage des navigateurs. Le journal est lié tard : les tests peuvent remplacer journaliser."""
        self.appairage = AW.AppairageWeb(
            fichier, lambda: self.rp_id, self.origines_permises, nom=self.nom, invite_jours=invite_jours,
            inactivite_s=self.sessions.duree_s, horloge=horloge, sur_evenement=self.evenement,
            sur_revocation=self.retirer_acces, journal=lambda t: journaliser(t))
        return self.appairage

    # Journal (S-W2)
    def brancher_journal(self, dossier, niveaux, lisibles=None, nom_appareil_ha=None):
        """Branche le journal : son dossier, les niveaux de vie privée (journal_web.Niveaux), la traduction des actions
        en phrases lisibles (texte vers liste) et le nom des appareils de la maison (identité vers nom)."""
        self.journal_dossier = Path(dossier)
        self.niveaux = niveaux
        self.lisibles = lisibles
        self.nom_appareil_ha = nom_appareil_ha

    def nom_appareil(self, appareil):
        """Nom lisible de l'appareil d'une entrée : un navigateur associé, un appareil de la maison, ou le micro du PC."""
        a = str(appareil or "")
        if not a:
            return "Micro du PC"
        if a.startswith("web:"):
            x = self._appareil(a.split("/", 1)[0])
            return x["nom"] if x else "Navigateur retiré"
        if self.nom_appareil_ha:
            try:
                return self.nom_appareil_ha(a) or "Appareil de la maison"
            except Exception:
                pass
        return "Appareil de la maison"

    def _abonnes_journal(self):
        """(connexion, spectateur) de chaque navigateur abonné au journal dont l'appareil est encore connu."""
        sortie = []
        for c in list(self.connexions.values()):
            if c.genre == "client" and c.abonne_journal:
                a = self._appareil(c.identite)
                if a is not None:
                    sortie.append((c, journal_web.spectateur_de(a)))
        return sortie

    def publier_ajout(self, ligne):
        """Une entrée vient d'être écrite : chaque navigateur abonné la reçoit sous la forme que son niveau de droit
        permet, ou ne la reçoit pas du tout (journal_web.projeter décide)."""
        if self.journal_dossier is None:
            return
        for c, spect in self._abonnes_journal():
            entree = journal_web.projeter(ligne, spect, self.lisibles, self.nom_appareil)
            if entree is not None:
                c.envoyer({"type": "journal_ajout", "entree": entree})

    def publier_etape(self, ident, auteur, nom, t):
        """Une étape d'une demande en cours : seul son auteur la reçoit. auteur = {appareil, personne}."""
        if self.journal_dossier is None or nom not in ETAPES_DIRECT:
            return
        for c, spect in self._abonnes_journal():
            if journal_web.auteur_visible_en_direct(auteur, spect):
                c.envoyer({"type": "journal_etape", "id": str(ident), "nom": str(nom), "t": str(t)})

    def _journal(self, conn, a, msg):
        """Réponses du journal, ouvertes à tout rôle : chacun ne voit que ce que journal_web.projeter lui laisse."""
        if self.journal_dossier is None:
            raise AW.ErreurAppairage("action")
        genre = msg.get("type")
        spect = journal_web.spectateur_de(a)
        if genre == "desabonner_journal":
            conn.abonne_journal = False
            return {"type": "journal_ferme"}
        if genre == "vie_privee":
            return self._reponse_niveau(spect)
        reprise = msg.get("reprise") if genre == "journal_page" else None
        entrees, plus = journal_web.lire(self.journal_dossier, spect, self.lisibles, self.nom_appareil,
                                         reprise=reprise if isinstance(reprise, str) else None)
        if genre == "abonner_journal":
            conn.abonne_journal = True
        return {"type": "journal" if genre == "abonner_journal" else "journal_page", "entrees": entrees, "plus": plus,
                "niveau": self.niveaux.niveau_de(spect.cle), "conserve_jours": journal_web.conserver_jours()}

    def _reponse_niveau(self, spect):
        return {"type": "vie_privee", "niveau": self.niveaux.niveau_de(spect.cle),
                "depuis": self.niveaux.depuis(spect.cle), "niveaux": list(journal_web.NIVEAUX),
                "conserve_jours": journal_web.conserver_jours()}

    def _appliquer_niveau(self, a, niveau):
        """Niveau de vie privée confirmé par la clé d'accès : il vaut pour les demandes à venir seulement."""
        spect = journal_web.spectateur_de(a)
        try:
            self.niveaux.definir(spect.cle, niveau)
        except ValueError:
            raise AW.ErreurAppairage("cible") from None
        return self._reponse_niveau(spect)

    def _effacer_journal(self, a):
        """Efface les entrées de ce spectateur (confirmé par la clé d'accès) et prévient chaque écran qui les montrait."""
        spect = journal_web.spectateur_de(a)
        retirees = journal_web.effacer(self.journal_dossier, spect)
        for c, autre in self._abonnes_journal():
            ids = [journal_web.id_de(l) for l in retirees
                   if journal_web.projeter(l, autre, lambda t: [], lambda x: "") is not None]
            if ids:
                c.envoyer({"type": "journal_retrait", "ids": ids})
        return {"type": "journal_efface", "n": len(retirees)}

    def evenement(self, cible, message, conn=None):
        """Aiguille un événement de l'appairage : le nouveau navigateur, les propriétaires connectés ou Home Assistant."""
        if cible == "ouverture":
            c = self.connexions.get(conn)
            if c:
                c.envoyer(message, fermer=message.get("etat") in ("interrompu", "fait") or None)
        elif cible == "proprietaires":
            for c in list(self.connexions.values()):
                if c.genre == "client" and self._est_proprietaire(c.identite):
                    c.envoyer({"type": "evenement", **message})
        elif cible == "ha":
            self.sur_ha(message)

    def retirer_acces(self, identite):
        """Un appareil est retiré : ses sessions sont révoquées, ses connexions coupées, les listes se rafraîchissent."""
        self.sessions.revoquer(identite=identite)
        self.quotas.oublier(identite)
        for c in list(self.connexions.values()):
            if c.identite == identite:
                c.envoyer(None, fermer=FERMETURE_REVOQUE)
        message = {"evenement": "appareils_change"}
        self.evenement("proprietaires", message)
        self.evenement("ha", message)

    def _appareil(self, identite):
        if identite == IDENTITE_WIFI:
            return dict(APPAREIL_WIFI) if self.wifi and self.appairage else None
        return self.appairage.appareils.par_identite(identite) if self.appairage else None

    def est_wifi(self, ip):
        """Vrai si l'adresse appartient à un réseau des invités du Wi-Fi."""
        if not self.wifi or not ip:
            return False
        try:
            a = ipaddress.ip_address(str(ip).split("%")[0])
        except ValueError:
            return False
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return any(a in r for r in self.wifi)

    def _est_proprietaire(self, identite):
        a = self._appareil(identite)
        return bool(a and a["role"] == AW.ROLE_PROPRIETAIRE)

    def _entretien(self):
        maintenant = time.monotonic()
        if maintenant - self._dernier_entretien < ENTRETIEN_S:
            return
        self._dernier_entretien = maintenant
        if self.appairage:
            self.appairage.purger()
        self.sessions.purger()
        self.quotas.purger()

    # Barrières d'entrée
    def hotes_permis(self):
        locaux = {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}
        return locaux | ({self.hote} if self.hote else set())

    def origines_permises(self):
        locales = {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}", f"http://[::1]:{self.port}"}
        return locales | ({f"https://{self.hote}"} if self.hote else set())

    def controle_entree(self, entetes):
        """None si Host et Origin conviennent, sinon la cause du refus."""
        if (entetes.get("Host") or "").strip().lower() not in self.hotes_permis():
            return "hôte refusé"
        origine = entetes.get("Origin")
        ouverture_ws = "websocket" in (entetes.get("Upgrade") or "").lower()
        if origine is None:
            return "origine absente" if ouverture_ws else None
        if origine.strip().lower() not in self.origines_permises():
            return "origine refusée"
        return None

    def session_de(self, entetes, ip=None):
        """(session, None) pour un cookie valide d'un appareil connu, sinon (None, cause). Quand l'appairage est
        branché, une session dont l'appareil a été retiré est refusée même si son cookie vit encore. Sans session
        valide, un navigateur d'un réseau des invités du Wi-Fi reçoit la session partagée de l'invité (ip : son
        adresse, celle de la connexion, jamais un en-tête)."""
        session, cause = self._session_cookie(entetes)
        if not session and self.appairage and self.est_wifi(ip):
            return {"identite": IDENTITE_WIFI, "wifi": True}, None
        return session, cause

    def _session_cookie(self, entetes):
        jeton, cause = lire_cookie(entetes)
        if not jeton:
            return None, cause
        session, cause = self.sessions.verifier(jeton)
        if not session:
            return None, cause
        if session["identite"] == IDENTITE_WIFI:
            return None, "appareil inconnu"
        if self.appairage:
            if self._appareil(session["identite"]) is None:
                return None, "appareil inconnu"
            self.appairage.toucher(session["identite"])
        return session, None

    # Réponses
    @staticmethod
    def reponse(statut, corps, genre="text/plain; charset=utf-8", cache=None, en_plus=None):
        donnees = corps if isinstance(corps, bytes) else corps.encode("utf-8")
        entetes = dict(ENTETES_SECURITE)
        if cache:
            entetes["Cache-Control"] = cache
        entetes["Content-Type"] = genre
        entetes["Content-Length"] = str(len(donnees))
        entetes.update(en_plus or {})
        return statut, entetes, donnees

    def refus(self, statut):
        return self.reponse(statut, "Accès refusé.\n")

    def json(self, statut, valeur, en_plus=None):
        return self.reponse(statut, json.dumps(valeur, ensure_ascii=False), "application/json; charset=utf-8",
                            en_plus=en_plus)

    def manifeste(self):
        icones = [
            {"src": "/icones/icone-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icones/icone-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icones/icone-masquable-512.png", "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ]
        corps = {"name": self.nom, "short_name": self.nom[:12], "description": f"Le client web de {self.nom}.",
                 "lang": "fr", "dir": "ltr", "start_url": "/", "scope": "/", "id": "/", "display": "standalone",
                 "orientation": "portrait", "background_color": "#F3EFE7", "theme_color": "#E8E2D6",
                 "icons": icones}
        return json.dumps(corps, ensure_ascii=False).encode("utf-8")

    def _service_worker(self):
        """Le service worker de la coquille (S-W9). Seul le gabarit de version est rempli : le nom du cache suit ainsi
        VERSION_CLIENT. Servi sans cache pour que le navigateur voie chaque nouvelle version."""
        if not _VERSION_SEMVER.fullmatch(VERSION_CLIENT):
            raise ValueError("VERSION_CLIENT doit être de la forme 1.2.3")
        try:
            texte = (DOSSIER / "sw.js").read_text(encoding="utf-8")
        except OSError:
            return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")
        return self.reponse(HTTPStatus.OK, texte.replace("{{version_client}}", VERSION_CLIENT), _JS, _NO_CACHE)

    def page(self, nom_fichier, wifi=False):
        """Une page HTML dont les modèles {{...}} sont remplis (valeurs échappées)."""
        modele = (DOSSIER / nom_fichier).read_text(encoding="utf-8")
        modele = _MODELE_ONGLETS.sub(lambda m: barre_onglets(m.group(2), self.nom, cache=bool(m.group(1)), wifi=wifi),
                                     modele)
        valeurs = {"nom_assistant": self.nom, "version_client": VERSION_CLIENT, "version_serveur": self.version,
                   "date": self.date}
        for cle, v in valeurs.items():
            modele = modele.replace("{{" + cle + "}}", html.escape(str(v), quote=True))
        return modele.encode("utf-8")

    def fichier(self, chemin):
        nom, genre, cache = FICHIERS[chemin]
        corps = self.page(nom) if genre == _HTML else (DOSSIER / nom).read_bytes()
        return self.reponse(HTTPStatus.OK, corps, genre, cache)

    def _fichier_protege(self, nom, genre, cache=_NO_CACHE, wifi=False):
        try:
            corps = self.page(nom, wifi) if genre == _HTML else (DOSSIER / nom).read_bytes()
        except OSError:
            return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")
        return self.reponse(HTTPStatus.OK, corps, genre, cache)

    def _vue3d(self):
        """La page de la vue 3D, avec sa propre CSP (empreintes des blocs en ligne). 404 si elle n'a pas été générée :
        l'écran Maison fonctionne alors sans maquette."""
        chemin = self.fichier_3d or maison.chemin(FICHIER_3D)
        try:
            texte = Path(chemin).read_text(encoding="utf-8")
        except OSError:
            return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")
        return self.reponse(HTTPStatus.OK, texte, _HTML, _NO_CACHE, {"Content-Security-Policy": csp_vue3d(texte)})

    def _morceau_3d(self, nom):
        chemin = Path(self.fichier_3d or maison.chemin(FICHIER_3D)).parent / "realiste" / nom
        try:
            donnees = chemin.read_bytes()
        except OSError:
            return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")
        return self.reponse(HTTPStatus.OK, donnees, cache=_CACHE_3D)

    # Parcours HTTP
    def _ouverture_websocket(self, ip, chemin, entetes, chiffre=True):
        ip_wifi = ip if chiffre else None
        if chemin == "/ws/appairage" and self.appairage:
            if sum(1 for c in self.connexions.values() if c.genre == "appairage") >= MAX_APPAIRAGES_WS:
                refus_journal(ip, "trop de connexions")
                return self.refus(HTTPStatus.SERVICE_UNAVAILABLE)
            return None
        if chemin == "/ws" and self.appairage:
            session, cause = self.session_de(entetes, ip_wifi)
            if not session:
                refus_journal(ip, cause)
                return self.refus(HTTPStatus.UNAUTHORIZED)
            return None
        # Un chemin inconnu n'apprend rien : même refus qu'une session absente quand il n'y en a pas.
        session, cause = self.session_de(entetes, ip_wifi)
        if not session:
            refus_journal(ip, cause)
            return self.refus(HTTPStatus.UNAUTHORIZED)
        refus_journal(ip, "chemin inconnu")
        return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")

    def _fin_appairage(self, ip, entetes):
        """Échange le ticket de fin d'appairage contre le cookie de session. Aucun détail sur la cause du refus."""
        appareil = self.appairage.consommer_ticket(entetes.get("X-Ticket")) if self.appairage else None
        if not appareil:
            refus_journal(ip, "ticket refusé")
            return self.reponse(HTTPStatus.UNAUTHORIZED, "Ticket refusé.\n")
        jeton = self.sessions.creer(AW.identite_de(appareil["id"]))
        return self.json(HTTPStatus.OK, {"ok": True, "role": appareil["role"], "nom": appareil["nom"]},
                         {"Set-Cookie": en_tete_cookie(jeton, self.sessions.duree_s)})

    def _oublier(self, ip, session, entetes):
        if (entetes.get("X-Confirme") or "") != "oui":
            refus_journal(ip, "confirmation absente")
            return self.reponse(HTTPStatus.BAD_REQUEST, "Confirmation absente.\n")
        try:
            dernier = self.appairage.oublier(session["identite"])
        except AW.ErreurAppairage:
            refus_journal(ip, "appareil inconnu")
            return self.reponse(HTTPStatus.UNAUTHORIZED, "Connexion requise.\n")
        return self.json(HTTPStatus.OK, {"ok": True, "dernier": bool(dernier)}, {
            "Set-Cookie": en_tete_cookie_efface(), "Clear-Site-Data": '"cache", "cookies", "storage"'})

    def traiter(self, ip, chemin, entetes, chiffre=True):
        """(statut, en-têtes, corps) pour une requête HTTP, ou None quand la requête peut devenir un WebSocket.
        chiffre : la requête vient de l'écoute chiffrée, seule à servir l'invité du Wi-Fi."""
        cause = self.controle_entree(entetes)
        if cause:
            refus_journal(ip, cause)
            return self.refus(HTTPStatus.FORBIDDEN)
        self._entretien()
        chemin = chemin.split("?", 1)[0].split("#", 1)[0]
        if "websocket" in (entetes.get("Upgrade") or "").lower():
            return self._ouverture_websocket(ip, chemin, entetes, chiffre)
        if chemin in FICHIERS:
            try:
                return self.fichier(chemin)
            except OSError:
                return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")
        if chemin == "/manifest.webmanifest":
            return self.reponse(HTTPStatus.OK, self.manifeste(), "application/manifest+json; charset=utf-8",
                                _NO_CACHE)
        if chemin == "/sw.js":
            return self._service_worker()
        if chemin == "/appairage/fin":
            return self._fin_appairage(ip, entetes)
        # Tout le reste exige une session valide, y compris les chemins qui n'existent pas.
        session, cause = self.session_de(entetes, ip if chiffre else None)
        if chemin in PAGES_PROTEGEES:
            nom, proprietaire = PAGES_PROTEGEES[chemin]
            if not session:
                refus_journal(ip, "chemin protégé sans session")
                return self.reponse(HTTPStatus.SEE_OTHER, "",
                                    en_plus={"Location": "/appairage", **purge_si_revoque(cause)})
            if session.get("wifi") and chemin not in PAGES_WIFI:
                return self.reponse(HTTPStatus.SEE_OTHER, "", en_plus={"Location": "/maison"})
            if proprietaire and not self._est_proprietaire(session["identite"]):
                refus_journal(ip, "droit insuffisant")
                return self.reponse(HTTPStatus.SEE_OTHER, "", en_plus={"Location": "/reglages"})
            return self._fichier_protege(nom, _HTML, wifi=bool(session.get("wifi")))
        if not session:
            refus_journal(ip, cause)
            return self.reponse(HTTPStatus.UNAUTHORIZED, "Connexion requise.\n", en_plus=purge_si_revoque(cause))
        if chemin in SCRIPTS_PROTEGES:
            nom, proprietaire = SCRIPTS_PROTEGES[chemin]
            if proprietaire and not self._est_proprietaire(session["identite"]):
                refus_journal(ip, "droit insuffisant")
                return self.reponse(HTTPStatus.FORBIDDEN, "Accès refusé.\n")
            return self._fichier_protege(nom, _JS)
        if chemin == "/vue3d":
            return self._vue3d()
        morceau = _MORCEAU_3D.fullmatch(chemin)
        if morceau:
            return self._morceau_3d(morceau.group(1))
        if chemin == "/api/etat":
            etat = {"session": True, "serveur": self.version}
            return self.json(HTTPStatus.OK, {**etat, "wifi": True} if session.get("wifi") else etat)
        if chemin == "/oublier" and self.appairage:
            return self._oublier(ip, session, entetes)
        return self.reponse(HTTPStatus.NOT_FOUND, "Introuvable.\n")

    # Boucles WebSocket
    @staticmethod
    def _lire(brut):
        """Un message du client : un objet JSON, sinon None. Les messages binaires sont refusés."""
        if not isinstance(brut, str):
            return None
        try:
            msg = json.loads(brut)
        except ValueError:
            return None
        return msg if isinstance(msg, dict) else None

    async def boucle_appairage(self, ws):
        """Le nouveau navigateur : saisie du code, création de la clé, attente de la confirmation du propriétaire."""
        conn = Connexion(next(self._ids), ws, "appairage")
        self.connexions[conn.id] = conn
        try:
            while True:
                delai = self.appairage.echeance(conn.id)
                try:
                    brut = await asyncio.wait_for(ws.recv(), INACTIF_APPAIRAGE_S if delai is None else delai + 0.05)
                except asyncio.TimeoutError:
                    rep = self.appairage.tick(conn.id) if delai is not None else None
                    conn.envoyer(rep, fermer=True)
                    break
                except websockets.ConnectionClosed:
                    break
                if len(brut) > TAILLE_MESSAGE:  # seule une demande vocale a le droit d'être grosse, et pas ici
                    conn.envoyer(None, fermer=CODE_TROP_GROS)
                    break
                msg = self._lire(brut)
                genre = msg.get("type") if msg else None
                if genre == "code":
                    rep = self.appairage.tenter_code(conn.id, msg.get("code"))
                elif genre == "creation":
                    rep = self.appairage.creation(conn.id, msg)
                else:  # « annuler », type inconnu ou message illisible : la connexion se ferme
                    break
                final = rep.get("etat") in ("interrompu", "limite")
                conn.envoyer(rep, fermer=final or None)
                if final:
                    break
        finally:
            self.appairage.oublier_connexion(conn.id)
            self.connexions.pop(conn.id, None)
            if ws.state.name != "CLOSED":
                conn.envoyer(None, fermer=True)
            await conn.vider()

    async def boucle_client(self, ws, identite):
        """Un navigateur associé : liste des appareils, association, révocation, oubli."""
        conn = Connexion(next(self._ids), ws, "client", identite)
        self.connexions[conn.id] = conn
        recents = deque()
        try:
            while True:
                try:
                    brut = await ws.recv()
                except websockets.ConnectionClosed:
                    break
                maintenant = time.monotonic()
                while recents and maintenant - recents[0] > LIMITE_MESSAGES[1]:
                    recents.popleft()
                recents.append(maintenant)
                if len(recents) > LIMITE_MESSAGES[0]:
                    conn.envoyer(None, fermer=1008)
                    break
                self._entretien()
                msg = self._lire(brut)
                if msg is None:
                    conn.envoyer(None, fermer=1008)
                    break
                if len(brut) > TAILLE_MESSAGE and msg.get("type") != demande_web.GENRE_VOIX:
                    conn.envoyer(None, fermer=CODE_TROP_GROS)
                    break
                try:
                    rep = self._client(conn, msg)
                except AW.ErreurAppairage as e:
                    rep = {"type": "erreur", "cause": e.cause}
                except demande_web.RefusDemande as e:
                    rep = self._erreur_demande(e, msg.get("type"))
                if asyncio.iscoroutine(rep):  # une demande acceptée : traitée à part, la connexion reste lisible
                    tache = asyncio.ensure_future(rep)
                    self._taches.add(tache)
                    tache.add_done_callback(self._taches.discard)
                    rep = None
                if rep is not None:
                    conn.envoyer(rep)
        finally:
            if self.appairage:
                self.appairage.oublier_connexion(conn.id)
            self.connexions.pop(conn.id, None)
            await conn.vider()

    def _client(self, conn, msg):
        """Réponse à un message d'un navigateur associé. Un rôle autre que propriétaire ne peut que se décrire, lire
        le journal qu'il a le droit de voir et régler sa propre vie privée (MESSAGES_TOUT_ROLE)."""
        a = self._appareil(conn.identite)
        if a is None:
            raise AW.ErreurAppairage("droit")
        proprietaire = a["role"] == AW.ROLE_PROPRIETAIRE
        genre = msg.get("type")
        if conn.identite == IDENTITE_WIFI and genre not in MESSAGES_WIFI:
            raise AW.ErreurAppairage("droit")
        if genre == "moi":
            dernier = proprietaire and sum(1 for x in self.appairage.appareils.tous()
                                           if x["role"] == AW.ROLE_PROPRIETAIRE) == 1
            return {"type": "moi", "appareil": self.appairage.vue_appareil(a), "proprietaire": proprietaire,
                    "dernier_proprietaire": dernier, "nom": self.nom,
                    "serveur": {"version": self.version, "date": self.date, "client": VERSION_CLIENT}}
        if genre in ("abonner_journal", "desabonner_journal", "journal_page", "vie_privee"):
            return self._journal(conn, a, msg)
        if not proprietaire and genre not in MESSAGES_TOUT_ROLE:
            raise AW.ErreurAppairage("droit")
        if genre == "appareils":
            return {"type": "appareils", "appareils": self.liste_appareils(conn.identite),
                    "ouverture": self.appairage.etat_ouverture()}
        if genre == "ouvrir":
            o = self.appairage.ouvrir(msg.get("nom"), msg.get("role"), conn.identite)
            return {"type": "ouverture", **o, "qr": self.qr_appairage(o["code"])}
        if genre == "annuler":
            self.appairage.annuler()
            return {"type": "annule"}
        if genre == "defi":
            options = self.appairage.defi(conn.id, conn.identite, msg.get("action"), msg.get("cible"))
            return {"type": "defi", "options": options}
        if genre == "preuve":
            res = self.appairage.preuve(conn.id, msg.get("reponse"))
            if res["action"] == "confirmer":
                return {"type": "confirme", "appareil": res["appareil"]}
            if res["action"] in AW.ACTIONS_PERSONNELLES:
                if res.get("identite") != conn.identite or self.journal_dossier is None:
                    raise AW.ErreurAppairage("preuve", "appareil")
                if res["action"] == "vie_privee":
                    return self._appliquer_niveau(a, res["cible"])
                return self._effacer_journal(a)
            return {"type": "revoque", "cible": res["cible"]}
        if genre in demande_web.GENRES:
            return self._demande(conn, a, genre, msg)
        if genre in maison_web.GENRES:
            return self._maison(conn, a, genre, msg)
        if genre in meteo_web.GENRES:
            return self._meteo(conn, a, genre, msg)
        if genre in routines_web.GENRES:
            return self._routines(conn, a, genre, msg)
        raise AW.ErreurAppairage("action")

    # Écran Maison (S-W4a)
    def _maison(self, conn, a, genre, msg):
        """Vue des pièces ou réglage d'une lampe ou de la télé. Le rôle est celui de l'appareil associé, la personne
        est le propriétaire pour un administrateur et personne pour les autres : rien de cela n'est lu dans le
        message. Rendu : une coroutine que boucle_client lance à part (Home Assistant peut être lent)."""
        if a["role"] not in AW.ROLES_WEB:
            raise AW.ErreurAppairage("droit")
        return self._traiter_maison(conn, a["role"], genre, msg)

    async def _traiter_maison(self, conn, role, genre, msg):
        try:
            if self.maison is None:
                raise maison_web.RefusMaison("indisponible")
            if genre == maison_web.GENRE_ETATS:
                rep = await self.maison.etats_pour(role)
            elif genre == maison_web.GENRE_AIR:
                rep = await self.maison.air_historique(role, msg)
            else:
                personne = acces.cle_habitant(maison.CLE_PROPRIETAIRE) if role == AW.ROLE_PROPRIETAIRE else None
                rep = await self.maison.regler(role, personne, msg)
        except maison_web.RefusMaison as e:
            rep = {"type": "erreur", "cause": e.cause, "genre": genre}
            if e.entite:
                rep["entite"] = e.entite
        except Exception as e:  # jamais le texte d'une exception vers le navigateur : seulement sa classe, en console
            print(f"Client web : maison en échec ({type(e).__name__})")
            rep = {"type": "erreur", "cause": "indisponible", "genre": genre}
        conn.envoyer(rep)

    # Écran Météo et mer (S-W5)
    def _meteo(self, conn, a, genre, msg):
        """Vue météo d'un point. Le rôle est celui de l'appareil associé, jamais celui du message. Rendu : une
        coroutine que boucle_client lance à part (les sources sont en cache mais peuvent être lentes à la première
        lecture)."""
        if a["role"] not in AW.ROLES_WEB:
            raise AW.ErreurAppairage("droit")
        return self._traiter_meteo(conn, a["role"], genre, msg)

    async def _traiter_meteo(self, conn, role, genre, msg):
        try:
            if self.meteo is None:
                raise meteo_web.RefusMeteo("indisponible")
            rep = await self.meteo.vue(role, msg)
        except meteo_web.RefusMeteo as e:
            rep = {"type": "erreur", "cause": e.cause, "genre": genre}
            if e.entite:
                rep["entite"] = e.entite
        except Exception as e:  # jamais le texte d'une exception vers le navigateur : seulement sa classe, en console
            print(f"Client web : météo en échec ({type(e).__name__})")
            rep = {"type": "erreur", "cause": "indisponible", "genre": genre}
        conn.envoyer(rep)

    # Écran Routines (S-W6)
    def _routines(self, conn, a, genre, msg):
        """Messages des routines. Schéma strict et droits du rôle vérifiés ici, avant le moteur. Le rôle est celui de
        l'appareil associé et la personne est tirée de la session (routines_web.personne_de) : rien de cela n'est lu
        dans le message. Rendu : une coroutine que boucle_client lance à part (un lancement peut durer)."""
        role = a["role"]
        if role not in AW.ROLES_WEB:
            raise AW.ErreurAppairage("droit")
        try:
            routines_web.valider(genre, msg, role)
        except routines_web.RefusRoutines as e:
            return {"type": "erreur", "cause": e.cause, "genre": genre}
        return self._traiter_routines(conn, role, genre, msg)

    async def _traiter_routines(self, conn, role, genre, msg):
        personne = routines_web.personne_de(role, conn.identite)
        try:
            if self.routines is None:
                raise routines_web.RefusRoutines("indisponible")
            rep = await self.routines(genre, msg, personne, role, conn.identite)
        except routines_web.RefusRoutines as e:
            rep = {"type": "erreur", "cause": e.cause, "genre": genre}
        except Exception as e:  # jamais le texte d'une exception vers le navigateur : seulement sa classe, en console
            print(f"Client web : routines en échec ({type(e).__name__})")
            rep = {"type": "erreur", "cause": "indisponible", "genre": genre}
        conn.envoyer(rep)

    def publier_routines_maj(self, version):
        """Le registre des routines a changé : chaque navigateur associé reçoit la version seulement, jamais le contenu,
        et redemande sa propre liste filtrée."""
        for c in list(self.connexions.values()):
            if c.genre == "client" and self._appareil(c.identite) is not None:
                c.envoyer({"type": "routines_maj", "version": version})

    # Demandes (S-W3)
    @staticmethod
    def _erreur_demande(refus, genre):
        rep = {"type": "erreur", "cause": refus.cause, "genre": genre if genre in demande_web.GENRES else None}
        if refus.attente_s:
            rep["attente_s"] = refus.attente_s
        return rep

    def _demande(self, conn, a, genre, msg):
        """Accepte une demande écrite ou parlée, ou la refuse. Tout ce qui compte vient de la session : le rôle et
        la personne sont ceux de l'appareil associé, le champ « personne » du message n'est jamais lu. Les refus
        sont levés ici (RefusDemande), la demande acceptée est rendue sous la forme d'une coroutine que
        boucle_client lance à part. Seul le texte (ou la transcription) part vers la chaîne des demandes, qui passe
        par le même point de contrôle que les autres appareils."""
        role = a["role"]
        if self.demandeur is None:
            raise demande_web.RefusDemande("indisponible")
        if role not in AW.ROLES_WEB or demande_web.quota(genre, role) <= 0:
            raise demande_web.RefusDemande("droit")
        if conn.demande_en_cours:
            raise demande_web.RefusDemande("occupe")
        texte = pcm = None
        if genre == "demande_texte":
            texte = demande_web.texte_valide(msg.get("texte"))
        else:
            pcm = demande_web.pcm_valide(msg.get("pcm"))
        self.quotas.compter(conn.identite, role, genre)
        personne = acces.cle_habitant(maison.CLE_PROPRIETAIRE) if role == AW.ROLE_PROPRIETAIRE else None
        demande = demande_web.Demande(genre, texte, pcm, demande_web.essai_du_message(msg), conn.identite, personne,
                                      role)
        conn.demande_en_cours = True
        return self._traiter_demande(conn, demande)

    async def _traiter_demande(self, conn, demande):
        try:
            res = await self.demandeur(demande)
            rep = {"type": "reponse", "genre": demande.genre, **res}
        except demande_web.RefusDemande as e:
            rep = self._erreur_demande(e, demande.genre)
        except Exception as e:  # jamais le texte d'une exception vers le navigateur : seulement sa classe, en console
            print(f"Client web : demande en échec ({type(e).__name__})")
            rep = self._erreur_demande(demande_web.RefusDemande("indisponible"), demande.genre)
        finally:
            conn.demande_en_cours = False
        conn.envoyer(rep)

    def liste_appareils(self, identite_courante=None):
        """Les appareils associés (sans clé), avec « en_ligne » pour ceux dont un navigateur est connecté."""
        en_ligne = {c.identite for c in self.connexions.values() if c.genre == "client"}
        return [{**v, "en_ligne": AW.identite_de(v["id"]) in en_ligne} for v in self.appairage.vue(identite_courante)]

    def qr_appairage(self, code):
        """QR code (data URI SVG) de l'adresse d'appairage, le code dans le fragment qui ne part jamais au serveur."""
        if not self.hote:
            return None
        import administration
        return administration._qr(f"https://{self.hote}/appairage#code={code}")

    async def traiter_websocket(self, ws):
        """Aiguille un WebSocket accepté : l'appairage d'un nouveau navigateur, ou le client d'un navigateur associé."""
        chemin = ws.request.path.split("?", 1)[0]
        if chemin == "/ws/appairage" and self.appairage:
            await self.boucle_appairage(ws)
            return
        if chemin == "/ws" and self.appairage:
            chiffre = ws.transport.get_extra_info("ssl_object") is not None
            ip = ws.remote_address[0] if ws.remote_address and chiffre else None
            session, _ = self.session_de(ws.request.headers, ip)
            if session:
                await self.boucle_client(ws, session["identite"])
                return
        await ws.close(code=1008, reason="refusé")


RECHARGER_CERTIFICAT_S = 6 * 3600


async def demarrer(adresse, port, version, sessions=None, service=None, https=None):
    """Démarre le serveur HTTP du client web sur adresse:port (port 0 : un port libre, pour les tests). Renvoie le
    serveur websockets, comme administration.demarrer. https : un ContexteHttps pour l'écoute chiffrée du réseau local,
    qui partage le service de l'écoute de la boucle locale (son port reste celui de la boucle, seul accepté dans Host
    avec le nom de client_web.hote)."""
    service = service or ServiceWeb(port, version, maison.maintenant().strftime("%d/%m/%Y"), sessions)

    def avant(connexion, requete):
        ip = connexion.remote_address[0] if connexion.remote_address else ""
        rep = service.traiter(ip, requete.path, requete.headers, chiffre=https is not None)
        if rep is None:
            return None
        statut, entetes, corps = rep
        return Response(statut.value, statut.phrase, Headers(entetes), corps)

    def apres(connexion, requete, reponse):
        for cle, valeur in ENTETES_SECURITE.items():
            if cle not in reponse.headers:
                reponse.headers[cle] = valeur
        return reponse

    serveur = await websockets.serve(service.traiter_websocket, adresse, port, process_request=avant,
                                     process_response=apres, max_size=TAILLE_MESSAGE_VOIX,
                                     ping_interval=20, ssl=https.ssl if https else None)
    if https:
        async def recharger():  # certificat renouvelé (Let's Encrypt, 90 jours) : relu sans redémarrer
            while True:
                await asyncio.sleep(RECHARGER_CERTIFICAT_S)
                if https.recharger():
                    print("Client web : certificat de l'écoute chiffrée rechargé")
        serveur.tache_certificat = asyncio.ensure_future(recharger())
    else:
        service.port = serveur.sockets[0].getsockname()[1]
    serveur.service_web = service
    return serveur
