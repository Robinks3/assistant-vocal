"""Annonces venues de Home Assistant : silence, contenu, destinataires, abonnement et reconnexion."""
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

import acces
import annonces

CONF = {"actives": True, "silence": {"debut": "22:00", "fin": "08:00"}}


def a(heure, jour=13):
    h, m = map(int, heure.split(":"))
    return datetime(2026, 12, jour, h, m, tzinfo=annonces.maison.ZONE)


@pytest.mark.parametrize("heure,parle", [("07:59", False), ("08:00", True), ("14:00", True), ("21:59", True),
                                         ("22:00", False), ("00:30", False)])
def test_voix_selon_l_heure(heure, parle):
    message, _ = annonces.preparer({"texte": "Le linge est prêt."}, a(heure), CONF)
    assert message["voix"] is parle


def test_affichage_de_nuit_jusqu_au_matin():
    assert annonces.fin_du_silence(a("23:00"), CONF) == a("08:00", 14)
    assert annonces.fin_du_silence(a("06:00"), CONF) == a("08:00")
    assert annonces.preparer({"texte": "x"}, a("23:00"), CONF)[0]["duree_s"] == 10 * 3600
    assert annonces.preparer({"texte": "x"}, a("12:00"), CONF)[0]["duree_s"] == 3600


def test_plage_de_silence_en_journee():
    conf = {"silence": {"debut": "13:00", "fin": "14:30"}}
    assert annonces.fin_du_silence(a("13:30"), conf) == a("14:30")
    assert annonces.fin_du_silence(a("14:30"), conf) is None


@pytest.mark.parametrize("silence", [None, "22:00", {}, {"debut": "22:00"}, {"debut": "25:00", "fin": "08:00"},
                                     {"debut": 22, "fin": 8}, {"debut": "08:00", "fin": "08:00"}])
def test_silence_mal_ecrit_ne_coupe_pas_la_voix(silence):
    assert annonces.fin_du_silence(a("23:00"), {"silence": silence}) is None


@pytest.mark.parametrize("donnees", [None, [], {}, {"texte": ""}, {"texte": "  \n "}, {"texte": 12}])
def test_sans_texte_rien(donnees):
    assert annonces.preparer(donnees, a("12:00"), CONF) == (None, False)


def test_texte_nettoye_et_borne():
    message, reserve = annonces.preparer({"titre": "Linge\x00", "texte": "Fini\n" + "a" * 500, "reserve": "oui"}, a("12:00"), CONF)
    assert message["titre"] == "Linge"
    assert message["texte"].startswith("Fini aaa") and len(message["texte"]) == annonces.TEXTE_MAX
    assert reserve is False  # seul true réserve


@pytest.mark.parametrize("conf,attendu", [({}, False), ({"actives": "true"}, False), ({"actives": True}, True)])
def test_eteintes_sans_reglage(conf, attendu):
    assert annonces.actives(conf) is attendu


class Sat:
    def __init__(self, identite, casse=False):
        self.identite, self.casse, self.recus = identite, casse, []

    async def envoyer(self, **message):
        if self.casse:
            raise ConnectionError
        self.recus.append(message)


def moteur_avec(monkeypatch, **roles):
    monkeypatch.setattr(acces, "role_effectif", lambda identite, appareils=None: roles[identite])
    sats = {n: Sat(n, casse=n == "perdu") for n in roles}
    return SimpleNamespace(satellites=set(sats.values()), appareils=None), sats


def test_destinataires(monkeypatch):
    moteur, sats = moteur_avec(monkeypatch, salon="administrateur", chambre="habitant", ami="invite", perdu="habitant")
    assert asyncio.run(annonces.annoncer(moteur, {"texte": "Fini."}, a("12:00"))) == 2
    assert sats["ami"].recus == [] and sats["salon"].recus[0]["texte"] == "Fini."
    assert asyncio.run(annonces.annoncer(moteur, {"texte": "Privé.", "reserve": True}, a("12:00"))) == 1
    assert len(sats["chambre"].recus) == 1 and len(sats["salon"].recus) == 2


def test_texte_absent_du_journal(monkeypatch, capsys):
    moteur, _ = moteur_avec(monkeypatch, salon="administrateur")
    asyncio.run(annonces.annoncer(moteur, {"titre": "Secret", "texte": "Phrase privée"}, a("12:00")))
    sortie = capsys.readouterr().out
    assert "Phrase" not in sortie and "Secret" not in sortie


def test_adresse():
    assert annonces.adresse_ws("http://supervisor/core") == "ws://supervisor/core/websocket"
    assert annonces.adresse_ws("https://ha.exemple:8123/") == "wss://ha.exemple:8123/api/websocket"


class FauxHA:
    """Une connexion : les messages à recevoir, puis la coupure."""

    def __init__(self, messages):
        self.messages, self.envoyes = [json.dumps(m) for m in messages], []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def recv(self):
        return self.messages.pop(0)

    async def send(self, texte):
        self.envoyes.append(json.loads(texte))

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        return self.messages.pop(0)


def derouler(monkeypatch, moteur, connexions):
    """Lance la tâche de fond sur des connexions successives, arrêtée quand il n'y en a plus."""
    restantes, attentes = list(connexions), []

    def connecter(adresse):
        if not restantes:
            raise asyncio.CancelledError
        c = restantes.pop(0)
        if isinstance(c, Exception):
            raise c
        return c

    async def dormir(s):
        attentes.append(s)

    monkeypatch.setattr(annonces.asyncio, "sleep", dormir)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(annonces.ecouter(moteur, "http://supervisor/core", "jeton-de-test", connecter))
    return attentes


ACCUEIL = [{"type": "auth_required"}, {"type": "auth_ok"}, {"id": 1, "type": "result", "success": True}]


def test_abonnement_puis_reconnexion(monkeypatch, capsys):
    moteur, sats = moteur_avec(monkeypatch, salon="administrateur")
    evenement = {"id": 1, "type": "event", "event": {"data": {"texte": "Le sèche-linge a fini."}}}
    premiere, seconde = FauxHA(ACCUEIL + [evenement]), FauxHA(ACCUEIL + [evenement])
    attentes = derouler(monkeypatch, moteur, [premiere, OSError(), OSError(), seconde])
    assert premiere.envoyes == [{"type": "auth", "access_token": "jeton-de-test"},
                                {"id": 1, "type": "subscribe_events", "event_type": "assistant_vocal_annonce"}]
    assert [m["texte"] for m in sats["salon"].recus] == ["Le sèche-linge a fini."] * 2
    assert attentes == [2, 5, 15, 2]  # le délai repart de zéro après une connexion réussie
    assert "jeton-de-test" not in capsys.readouterr().out


def test_jeton_refuse(monkeypatch, capsys):
    moteur, _ = moteur_avec(monkeypatch, salon="administrateur")
    refus = lambda: FauxHA([{"type": "auth_required"}, {"type": "auth_invalid"}])
    derouler(monkeypatch, moteur, [refus(), refus()])
    assert capsys.readouterr().out.count("jeton refusé") == 1  # une ligne par panne, pas une par essai
