#!/usr/bin/env bash
# Installe ou met à jour l'assistant sur la machine reseau.ssh_ha de la configuration, à côté d'un Home Assistant en
# conteneur. L'image est construite là-bas (python:3.12-slim et des paquets déjà compilés, aucune compilation).
# Sans clés enregistrées, rien ne démarre : lancer ensuite saisir-cles.sh sur la machine. Les données, les voix et les
# clés déjà présentes ne sont pas touchées.
set -euo pipefail
ICI="$(cd "$(dirname "$0")" && pwd)"
MAISON="${ASSISTANT_VOCAL_CONFIG:-$ICI/../../config}"
PY=""
for c in python3 python; do
    if "$c" -c 'import json' >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python introuvable (python3 ou python)." >&2; exit 1; }
HOTE="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reseau"]["ssh_ha"])' "$MAISON/maison.json" | tr -d '\r')"
VERSION="$(sed -n 's/^version: *"\{0,1\}\([0-9.]*\).*/\1/p' "$ICI/../jarvis/config.yaml" | head -1)"
[ -n "$VERSION" ] || { echo "Version introuvable dans ha-app/jarvis/config.yaml." >&2; exit 1; }
ETAPE="$(mktemp -d)"
trap 'rm -rf "$ETAPE"' EXIT
ASSISTANT_VOCAL_CONFIG="$MAISON" bash "$ICI/../deployer.sh" --dossier "$ETAPE/image"
cp "$ICI/compose.yaml" "$ICI/lancer-phrases.py" "$ICI/saisir-cles.sh" "$ICI/code-web.sh" "$ICI/reseau-local.sh" "$ETAPE/"
printf 'ASSISTANT_VERSION=%s\n' "$VERSION" > "$ETAPE/version.env"
tar -C "$ETAPE" -cf - . | ssh "$HOTE" 'set -e
d=~/assistant-vocal; mkdir -p "$d"; rm -rf "$d/image"
tar --no-same-owner -C "$d" -xf -
cd "$d"; chmod 700 .; chmod 755 saisir-cles.sh code-web.sh reseau-local.sh; chmod 644 lancer-phrases.py
# Les autres réglages de .env (VOIX, FUSEAU, PORT_WEB), propres à la machine, sont gardés.
{ cat version.env; if [ -f .env ]; then grep -v "^ASSISTANT_VERSION=" .env || true; fi; } > .env.neuf
mv .env.neuf .env; rm version.env
ASSISTANT_VERSION="$(sed -n "s/^ASSISTANT_VERSION=//p" .env)"
nice docker build -q -t "assistant-vocal:$ASSISTANT_VERSION" image
if [ -s jeton-ha.env ] && [ -s secrets.env ]; then docker compose up -d; docker compose ps
else echo "Image $ASSISTANT_VERSION prête, rien de démarré : lancer ~/assistant-vocal/saisir-cles.sh sur cette machine."; fi'
