"""Petit serveur d'essai du prototype réaliste, sur 127.0.0.1 seulement.

Sert le dossier donné (genere/realiste/ de la configuration par défaut) et range les mesures que le prototype envoie
avec ?mesure=1 (POST /mesure) dans mesures/ de ce dossier. Pour la tablette : adb reverse tcp:PORT tcp:PORT, puis
ouvrir http://127.0.0.1:PORT/prototype.html?mesure=1 sur la tablette. Rien n'est exposé sur le réseau local.

Usage : python carte/3d/realiste/serveur_essai.py [--port 8700] [--dossier chemin]
"""
import argparse
import html
import json
import re
import sys
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ICI = Path(__file__).resolve().parent


AVIS = {"garder": "Je garde", "retravailler": "À retravailler", "non": "Non"}


class Gestion(SimpleHTTPRequestHandler):
    def do_GET(self):
        # avis en un clic depuis les planches du canevas : /avis?planche=nom&avis=garder (rangé dans avis.json)
        if self.path.startswith("/avis"):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            planche = (q.get("planche") or [""])[0][:80]
            avis = (q.get("avis") or [""])[0]
            fichier = Path(self.directory) / "avis.json"
            tous = json.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else []
            if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", planche) and avis in AVIS:
                tous.append({"planche": planche, "avis": avis, "quand": time.strftime("%Y-%m-%d %H:%M:%S")})
                fichier.write_text(json.dumps(tous, ensure_ascii=False, indent=1), encoding="utf-8")
                titre = f"Avis noté : {AVIS[avis]}"
            else:
                titre = "Avis de la vue 3D réaliste"
            derniers = {}
            for a in tous:
                derniers[a["planche"]] = a
            lignes = "".join(f"<li>{html.escape(k)} : {html.escape(AVIS[v['avis']])} ({v['quand']})</li>"
                             for k, v in derniers.items())
            corps = (f"<!doctype html><meta charset=utf-8><title>{titre}</title><body style='background:#000;"
                     f"color:#ddd;font:18px system-ui;padding:40px'><h1 style='font-weight:400'>{titre}</h1>"
                     f"<p>Tu peux fermer cet onglet. Dernier avis par planche :</p><ul>{lignes}</ul></body>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)
            return
        super().do_GET()

    def do_POST(self):
        m = re.fullmatch(r"/capture/([A-Za-z0-9_-]{1,80})", self.path)
        if m:
            n = min(int(self.headers.get("Content-Length", 0)), 30_000_000)
            dossier = Path(self.directory) / "captures"
            dossier.mkdir(exist_ok=True)
            (dossier / f"{m.group(1)}.png").write_bytes(self.rfile.read(n))
            print("capture rangée :", m.group(1), flush=True)
            self.send_response(204)
            self.end_headers()
            return
        if self.path != "/mesure":
            self.send_error(404)
            return
        n = min(int(self.headers.get("Content-Length", 0)), 200_000)
        corps = self.rfile.read(n)
        try:
            donnees = json.loads(corps)
        except ValueError:
            self.send_error(400)
            return
        dossier = Path(self.directory) / "mesures"
        dossier.mkdir(exist_ok=True)
        nom = dossier / time.strftime("mesure-%Y%m%d-%H%M%S.json")
        nom.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
        print("mesure rangée :", nom, flush=True)
        self.send_response(204)
        self.end_headers()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8700)
    ap.add_argument("--dossier", default=None)
    a = ap.parse_args()
    if a.dossier:
        dossier = Path(a.dossier)
    else:
        sys.path.insert(0, str(ICI.parent))
        import generer_3d as g3
        dossier = g3.maison.chemin("genere/realiste")
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), partial(Gestion, directory=str(dossier)))
    print(f"prototype réaliste : http://127.0.0.1:{a.port}/prototype.html (dossier {dossier})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
