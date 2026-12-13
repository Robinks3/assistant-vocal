#!/usr/bin/env bash
# Saisie des clés sur la machine elle-même, puis démarrage. Rien n'est affiché ni passé en argument.
# Une réponse vide garde la valeur déjà enregistrée. Le jeton des satellites est tiré au hasard une seule fois.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
umask 077
valeur() { [ -f "$1" ] && sed -n "s/^$2=//p" "$1" | head -1 || true; }

read -rsp "Jeton longue durée de Home Assistant (la saisie reste invisible) : " ha; echo
ha="${ha:-$(valeur jeton-ha.env HA_TOKEN)}"
[ -n "$ha" ] || { echo "Jeton de Home Assistant obligatoire." >&2; exit 1; }
code="$(printf 'header = "Authorization: Bearer %s"\n' "$ha" | curl -s -o /dev/null -w '%{http_code}' -m 10 -K - http://127.0.0.1:8123/api/ || true)"
[ "$code" = 200 ] || { echo "Home Assistant refuse ce jeton (réponse $code). Rien n'a été enregistré." >&2; exit 1; }
echo "Jeton accepté par Home Assistant."

read -rsp "Clé de l'API d'Anthropic (Entrée pour s'en passer) : " cle; echo
cle="${cle:-$(valeur secrets.env ANTHROPIC_API_KEY)}"
satellite="$(valeur secrets.env SATELLITE_JETON)"
satellite="${satellite:-$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')}"

printf 'HA_TOKEN=%s\n' "$ha" > jeton-ha.env
printf 'ANTHROPIC_API_KEY=%s\nSATELLITE_JETON=%s\n' "$cle" "$satellite" > secrets.env
chmod 600 jeton-ha.env secrets.env
[ -n "$cle" ] || echo "Sans clé Anthropic : les commandes connues marchent, pas les questions libres."
docker compose up -d
docker compose ps
