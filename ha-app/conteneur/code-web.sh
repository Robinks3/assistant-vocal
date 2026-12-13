#!/usr/bin/env bash
# Affiche le code qui associe le premier navigateur au client web (15 minutes, usage unique). À lancer sur la machine.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
grep -Eq '^PORT_WEB=[1-9]' .env || { echo "Client web coupé : ajouter PORT_WEB=8767 à .env, puis docker compose up -d." >&2; exit 1; }
docker exec assistant-vocal rm -f /data/amorcage_web.json  # sinon un ancien code serait affiché
docker compose restart assistant >/dev/null 2>&1
echo "L'assistant redémarre, une demi-minute..."
for _ in $(seq 60); do
    sleep 1
    code="$(docker exec assistant-vocal sed -n 's/.*"code": *"\([0-9]*\)".*/\1/p' /data/amorcage_web.json 2>/dev/null || true)"
    [ -z "$code" ] || { echo "Code à saisir dans la page d'association : $code"; exit 0; }
done
echo "Pas de code : un propriétaire est déjà associé, ou le serveur n'a pas démarré (docker logs assistant-vocal)." >&2
exit 1
