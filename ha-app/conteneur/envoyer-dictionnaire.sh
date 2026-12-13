#!/usr/bin/env bash
# Transfère le dictionnaire dans un Home Assistant en conteneur (ha-app/configurer-ha.py), depuis le conteneur de
# l'assistant déjà démarré : le jeton de Home Assistant reste sur la machine. Avec --essai, rien n'est envoyé.
set -euo pipefail
ICI="$(cd "$(dirname "$0")" && pwd)"
MAISON="${ASSISTANT_VOCAL_CONFIG:-$ICI/../../config}"
case "${1:-}" in ""|--essai) ;; *) echo "Usage : $0 [--essai]" >&2; exit 2;; esac
PY=""
for c in python3 python; do
    if "$c" -c 'import json' >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python introuvable (python3 ou python)." >&2; exit 1; }
HOTE="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reseau"]["ssh_ha"])' "$MAISON/maison.json" | tr -d '\r')"
tar -C "$ICI/../.." -cf - ha-app/configurer-ha.py poc/outils/ha_registre.py | ssh "$HOTE" "docker exec -i \
-e PYTHONPATH=/app -e ASSISTANT_VOCAL_CONFIG=/app/config -e JARVIS_DONNEES=/data assistant-vocal sh -c '
d=\$(mktemp -d); trap \"rm -rf \$d\" EXIT; tar --no-same-owner -C \"\$d\" -xf - && python3 \"\$d/ha-app/configurer-ha.py\" ${1:-}'"
