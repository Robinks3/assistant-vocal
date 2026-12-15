"""Client web sur le réseau local (0.69.0) : écoute chiffrée, invité du Wi-Fi sans appairage."""
import asyncio
import datetime
import http.client
import ipaddress
import json
import os
import ssl
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import serveur_web as W

NOM = "maison.exemple.fr"
LAN = ("10.0.0.0/24",)


@pytest.fixture(autouse=True)
def silence(monkeypatch):
    monkeypatch.setattr(W, "journaliser", lambda t: None)


def service(tmp_path, wifi=LAN, appairage=True):
    s = W.ServiceWeb(8767, "9.9.9", "15/12/2026", W.Sessions(duree_s=1000), hote=NOM, nom="Iris",
                     wifi=W.reseaux_wifi(list(wifi)))
    if appairage:
        s.brancher_appairage(tmp_path / "appareils_web.json")
    return s


def entetes(**en_plus):
    return {"Host": NOM, **en_plus}


# Réseaux retenus
def test_seuls_les_reseaux_prives_sont_retenus():
    r = W.reseaux_wifi(["10.0.0.0/24", "10.0.0.0/8", "fd00::/64", "127.0.0.0/8", "8.8.8.0/24",
                        "100.64.0.0/10", "0.0.0.0/0", "pas un réseau", 42])
    assert [str(x) for x in r] == ["10.0.0.0/24", "10.0.0.0/8", "fd00::/64"]


def test_sans_reglage_aucun_invite():
    assert W.reseaux_wifi([]) == ()
    assert W.reseaux_wifi("10.0.0.0/24") == ()


def test_est_wifi(tmp_path):
    s = service(tmp_path)
    assert s.est_wifi("10.0.0.10")
    assert s.est_wifi("::ffff:10.0.0.10")
    assert not s.est_wifi("203.0.113.12")
    assert not s.est_wifi("127.0.0.1")
    assert not s.est_wifi("")
    assert not s.est_wifi("pas une adresse")
    assert not service(tmp_path, wifi=()).est_wifi("10.0.0.10")


# Session de l'invité
def test_un_telephone_du_wifi_recoit_la_session_invite(tmp_path):
    s = service(tmp_path)
    session, cause = s.session_de(entetes(), "10.0.0.10")
    assert cause is None and session["identite"] == W.IDENTITE_WIFI and session["wifi"]
    assert s._appareil(W.IDENTITE_WIFI)["role"] == "invite"


def test_hors_du_wifi_pas_de_session(tmp_path):
    s = service(tmp_path)
    for ip in ("203.0.113.12", "127.0.0.1", None):
        session, cause = s.session_de(entetes(), ip)
        assert session is None and cause == "cookie absent"


def test_sans_appairage_branche_pas_d_invite(tmp_path):
    s = service(tmp_path, appairage=False)
    assert s.session_de(entetes(), "10.0.0.10")[0] is None
    assert s._appareil(W.IDENTITE_WIFI) is None


def test_sans_reseau_l_identite_wifi_n_existe_pas(tmp_path):
    s = service(tmp_path, wifi=())
    assert s._appareil(W.IDENTITE_WIFI) is None


def test_un_cookie_valide_garde_son_appareil_sur_le_wifi(tmp_path):
    s = service(tmp_path)
    s.appairage.appareils.ajouter({"id": "0a1b2c3d", "nom": "Téléphone", "role": "administrateur", "cree": 1,
                                   "dernier": 1, "expire": None,
                                   "credential": {"id": "x", "cle": "y", "compteur": 0}})
    jeton = s.sessions.creer("web:0a1b2c3d")
    session, cause = s.session_de(entetes(Cookie=f"{W.NOM_COOKIE}={jeton}"), "10.0.0.10")
    assert cause is None and session["identite"] == "web:0a1b2c3d" and not session.get("wifi")


def test_un_cookie_ne_peut_pas_porter_l_identite_wifi(tmp_path):
    s = service(tmp_path)
    jeton = s.sessions.creer(W.IDENTITE_WIFI)
    session, cause = s.session_de(entetes(Cookie=f"{W.NOM_COOKIE}={jeton}"), "203.0.113.12")
    assert session is None and cause == "appareil inconnu"


# Pages et messages
def test_pages_permises_a_l_invite(tmp_path):
    s = service(tmp_path)
    statut, _, corps = s.traiter("10.0.0.10", "/maison", entetes())
    assert statut.value == 200
    assert b'href="/journal"' not in corps and b'href="/maison"' in corps
    for chemin in ("/journal", "/reglages", "/routines", "/vie-privee", "/associer"):
        statut, en_tetes, _ = s.traiter("10.0.0.10", chemin, entetes())
        assert statut.value == 303 and en_tetes["Location"] == "/maison", chemin


def test_etat_dit_wifi(tmp_path):
    s = service(tmp_path)
    statut, _, corps = s.traiter("10.0.0.10", "/api/etat", entetes())
    assert statut.value == 200 and json.loads(corps)["wifi"] is True
    statut, _, _ = s.traiter("203.0.113.12", "/api/etat", entetes())
    assert statut.value == 401


def test_hote_toujours_controle(tmp_path):
    s = service(tmp_path)
    statut, _, _ = s.traiter("10.0.0.10", "/maison", {"Host": "203.0.113.2"})
    assert statut.value == 403


class Conn:
    identite = W.IDENTITE_WIFI
    id = 1


@pytest.mark.parametrize("genre", ["abonner_journal", "journal_page", "vie_privee", "appareils", "ouvrir", "defi",
                                   "preuve", "routines_liste"])
def test_messages_refuses_a_l_invite(tmp_path, genre):
    s = service(tmp_path)
    with pytest.raises(W.AW.ErreurAppairage):
        s._client(Conn(), {"type": genre})


def test_moi_pour_l_invite(tmp_path):
    rep = service(tmp_path)._client(Conn(), {"type": "moi"})
    assert rep["appareil"]["nom"] == "Invité du Wi-Fi" and rep["appareil"]["role"] == "invite"
    assert rep["proprietaire"] is False


def test_la_barre_de_l_invite_n_a_pas_de_journal():
    assert 'href="/journal"' in W.barre_onglets("maison", "Iris")
    barre = W.barre_onglets("maison", "Iris", wifi=True)
    assert 'href="/journal"' not in barre and 'href="/meteo"' in barre and "onglet-micro" in barre


# Écoute chiffrée
def certificat(dossier, nom=NOM, jours=30):
    cle = ec.generate_private_key(ec.SECP256R1())
    sujet = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nom)])
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(sujet).issuer_name(sujet).public_key(cle.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(maintenant - datetime.timedelta(days=1))
            .not_valid_after(maintenant + datetime.timedelta(days=jours))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(nom)]), critical=False)
            .sign(cle, hashes.SHA256()))
    (dossier / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (dossier / "cle.pem").write_bytes(cle.private_bytes(serialization.Encoding.PEM,
                                                        serialization.PrivateFormat.PKCS8,
                                                        serialization.NoEncryption()))
    return dossier / "cert.pem", dossier / "cle.pem", cert


def test_ecoute_https_lue_de_la_configuration(monkeypatch):
    monkeypatch.setattr(W.maison, "CLIENT_WEB", {"https": {"port": 8443, "certificat": "https/a.pem",
                                                           "cle": "https/b.pem"}})
    assert W.ecoute_https() == (8443, "https/a.pem", "https/b.pem")
    for mauvais in ({"port": 0, "certificat": "a", "cle": "b"}, {"port": 8443, "certificat": "a"}, "8443"):
        monkeypatch.setattr(W.maison, "CLIENT_WEB", {"https": mauvais})
        assert W.ecoute_https() is None


def test_contexte_https_recharge_un_certificat_renouvele(tmp_path):
    c, k, premier = certificat(tmp_path)
    contexte = W.ContexteHttps(c, k)
    assert contexte.recharger() is False
    certificat(tmp_path, jours=90)
    t = time.time() + 10
    os.utime(c, (t, t))
    assert contexte.recharger() is True
    (tmp_path / "cle.pem").write_text("abîmé")
    os.utime(k, (t + 10, t + 10))
    assert contexte.recharger() is False  # l'ancien certificat reste en service


def test_contexte_https_absent_au_depart(tmp_path):
    with pytest.raises(OSError):
        W.ContexteHttps(tmp_path / "rien.pem", tmp_path / "rien.key")


def test_ecoute_chiffree_de_bout_en_bout(tmp_path):
    c, k, cert = certificat(tmp_path)
    s = service(tmp_path, wifi=("127.0.0.0/8",))
    s.wifi = (ipaddress.ip_network("127.0.0.0/8"),)  # la boucle n'est jamais permise par la configuration : test seul

    async def deroule():
        serveur = await W.demarrer("127.0.0.1", 0, "9.9.9", service=s, https=W.ContexteHttps(c, k))
        port = serveur.sockets[0].getsockname()[1]
        try:
            assert s.port == 8767  # le port de la boucle locale reste celui du service

            def requete():
                ctx = ssl.create_default_context(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
                ctx.check_hostname = False  # certificat vérifié, nom attendu par le Host seulement (127.0.0.1 ici)
                conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=ctx)
                conn.request("GET", "/api/etat", headers={"Host": NOM})
                r = conn.getresponse()
                corps = r.read()
                conn.close()
                return r.status, corps
            return await asyncio.get_running_loop().run_in_executor(None, requete)
        finally:
            serveur.tache_certificat.cancel()
            serveur.close()
            await serveur.wait_closed()

    statut, corps = asyncio.run(deroule())
    assert statut == 200 and json.loads(corps)["wifi"] is True


def test_l_ecoute_en_clair_ne_sert_jamais_l_invite(tmp_path):
    s = service(tmp_path)
    statut, _, _ = s.traiter("10.0.0.10", "/api/etat", entetes(), chiffre=False)
    assert statut.value == 401
    statut, _, _ = s.traiter("10.0.0.10", "/maison", entetes(), chiffre=False)
    assert statut.value == 303
    statut, _, _ = s.traiter("10.0.0.10", "/ws", entetes(Upgrade="websocket", Origin=f"https://{NOM}"),
                             chiffre=False)
    assert statut.value == 401


def test_ecoute_en_clair_de_bout_en_bout(tmp_path):
    s = service(tmp_path)
    s.wifi = (ipaddress.ip_network("127.0.0.0/8"),)

    async def deroule():
        serveur = await W.demarrer("127.0.0.1", 0, "9.9.9", service=s)
        port = serveur.sockets[0].getsockname()[1]
        try:
            def requete():
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/etat", headers={"Host": f"127.0.0.1:{port}"})
                r = conn.getresponse()
                r.read()
                conn.close()
                return r.status
            return await asyncio.get_running_loop().run_in_executor(None, requete)
        finally:
            serveur.close()
            await serveur.wait_closed()

    assert asyncio.run(deroule()) == 401


def test_websocket_chiffre_de_l_invite(tmp_path):
    import websockets
    c, k, cert = certificat(tmp_path)
    s = service(tmp_path)
    s.wifi = (ipaddress.ip_network("127.0.0.0/8"),)

    async def deroule():
        serveur = await W.demarrer("127.0.0.1", 0, "9.9.9", service=s, https=W.ContexteHttps(c, k))
        port = serveur.sockets[0].getsockname()[1]
        ctx = ssl.create_default_context(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
        ctx.check_hostname = False
        try:
            async with websockets.connect(f"wss://{NOM}/ws", ssl=ctx, origin=f"https://{NOM}", host="127.0.0.1",
                                          port=port) as ws:
                await ws.send(json.dumps({"type": "moi"}))
                return json.loads(await asyncio.wait_for(ws.recv(), 5))
        finally:
            serveur.tache_certificat.cancel()
            serveur.close()
            await serveur.wait_closed()

    rep = asyncio.run(deroule())
    assert rep["type"] == "moi" and rep["appareil"]["nom"] == "Invité du Wi-Fi"
