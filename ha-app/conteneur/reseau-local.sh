#!/usr/bin/env bash
# Client web sur le réseau local en https (0.69.0), à lancer sur la machine. Le nom (NOM_LOCAL dans .env) est un
# sous-domaine d'une zone gérée chez OVH : il pointe vers l'adresse locale de la machine, et son certificat Let's
# Encrypt est obtenu par le DNS (le défi DNS-01), sans rien ouvrir sur internet.
#
#   reseau-local.sh cles        saisie des clés de l'API d'OVH (invisibles, dans ovh.env lisible par son seul
#                               propriétaire). Les créer sur https://eu.api.ovh.com/createToken/ avec les seuls droits
#                               GET, POST, PUT et DELETE sur /domain/zone/<zone>/* (NOM_LOCAL réglé avant)
#   reseau-local.sh adresse     met l'enregistrement A du nom à l'adresse locale actuelle, s'il a changé
#   reseau-local.sh certificat  obtient ou renouvelle le certificat (image goacme/lego), le copie dans donnees/https
#   reseau-local.sh tout        adresse puis certificat (la minuterie quotidienne lance celui-ci)
#   reseau-local.sh minuterie   installe la minuterie quotidienne (crontab de l'utilisateur)
#
# Rien n'est affiché des clés, rien n'est passé en argument : lego les reçoit par un fichier d'environnement.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
umask 077
LEGO=goacme/lego:v4.21.0
valeur() { [ -f "$1" ] && sed -n "s/^$2=//p" "$1" | head -1 || true; }
NOM="$(valeur .env NOM_LOCAL)"
COURRIEL="$(valeur .env COURRIEL_LETSENCRYPT)"

exiger_nom() {
    [ -n "$NOM" ] || { echo "Ajouter NOM_LOCAL=<nom complet> au fichier .env (sous-domaine d'une zone OVH)." >&2; exit 1; }
    [ -f ovh.env ] || { echo "Clés d'OVH absentes : lancer d'abord « $0 cles »." >&2; exit 1; }
}

adresse_locale() { ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1; }

# Appel signé à l'API d'OVH (méthode, chemin, corps JSON éventuel). Les clés sont lues dans ovh.env par Python.
ovh() {
    python3 - "$@" <<'PY'
import hashlib, json, sys, time, urllib.request
cles = dict(l.strip().split("=", 1) for l in open("ovh.env", encoding="utf-8") if "=" in l)
methode, chemin = sys.argv[1], sys.argv[2]
corps = sys.argv[3] if len(sys.argv) > 3 else ""
base = "https://" + {"ovh-eu": "eu.api.ovh.com", "ovh-ca": "ca.api.ovh.com"}.get(cles.get("OVH_ENDPOINT", "ovh-eu"),
                                                                                    "eu.api.ovh.com") + "/1.0"
with urllib.request.urlopen(base + "/auth/time", timeout=15) as r:
    t = r.read().decode().strip()
url = base + chemin
signature = "$1$" + hashlib.sha1("+".join([cles["OVH_APPLICATION_SECRET"], cles["OVH_CONSUMER_KEY"], methode, url,
                                          corps, t]).encode()).hexdigest()
req = urllib.request.Request(url, data=corps.encode() if corps else None, method=methode, headers={
    "X-Ovh-Application": cles["OVH_APPLICATION_KEY"], "X-Ovh-Consumer": cles["OVH_CONSUMER_KEY"],
    "X-Ovh-Timestamp": t, "X-Ovh-Signature": signature, "Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20) as r:
    sys.stdout.write(r.read().decode())
PY
}

cles() {
    local cle secret client
    [ -n "$NOM" ] || { echo "Ajouter d'abord NOM_LOCAL=<nom complet> au fichier .env." >&2; exit 1; }
    read -rsp "Application key d'OVH (invisible) : " cle; echo
    read -rsp "Application secret d'OVH (invisible) : " secret; echo
    read -rsp "Consumer key d'OVH (invisible) : " client; echo
    [ -n "$cle" ] && [ -n "$secret" ] && [ -n "$client" ] || { echo "Les trois clés sont obligatoires." >&2; exit 1; }
    printf 'OVH_ENDPOINT=ovh-eu\nOVH_APPLICATION_KEY=%s\nOVH_APPLICATION_SECRET=%s\nOVH_CONSUMER_KEY=%s\n' \
        "$cle" "$secret" "$client" > ovh.env
    chmod 600 ovh.env
    # Contrôle avec les seuls droits demandés (la zone), pas /auth/currentCredential qui en exige d'autres.
    if ovh GET "/domain/zone/${NOM#*.}/record?fieldType=A" >/dev/null; then echo "Clés acceptées par OVH pour la zone ${NOM#*.}."
    else rm -f ovh.env; echo "OVH refuse ces clés, rien n'a été enregistré." >&2; exit 1; fi
}

adresse() {
    exiger_nom
    local ip zone sous ids id actuelle
    ip="$(adresse_locale)"
    [ -n "$ip" ] || { echo "Adresse locale introuvable." >&2; exit 1; }
    zone="${NOM#*.}"; sous="${NOM%%.*}"
    ids="$(ovh GET "/domain/zone/$zone/record?fieldType=A&subDomain=$sous")"
    id="$(python3 -c 'import json,sys; l=json.loads(sys.argv[1]); print(l[0] if l else "")' "$ids")"
    if [ -n "$id" ]; then
        actuelle="$(ovh GET "/domain/zone/$zone/record/$id" | python3 -c 'import json,sys; print(json.load(sys.stdin)["target"])')"
        [ "$actuelle" = "$ip" ] && { echo "$NOM pointe déjà vers $ip."; return 0; }
        ovh PUT "/domain/zone/$zone/record/$id" "{\"target\":\"$ip\",\"ttl\":300}" >/dev/null
    else
        ovh POST "/domain/zone/$zone/record" "{\"fieldType\":\"A\",\"subDomain\":\"$sous\",\"target\":\"$ip\",\"ttl\":300}" >/dev/null
    fi
    ovh POST "/domain/zone/$zone/refresh" >/dev/null
    echo "$NOM pointe maintenant vers $ip."
}

certificat() {
    exiger_nom
    mkdir -p lego donnees/https
    local courriel=()  # facultatif : Let's Encrypt n'envoie plus d'avis d'expiration
    [ -z "$COURRIEL" ] || courriel=(--email "$COURRIEL")
    local action=run
    [ -f "lego/certificates/$NOM.crt" ] && action="renew --days 30"
    # shellcheck disable=SC2086
    docker run --rm --env-file ovh.env -v "$PWD/lego:/lego" "$LEGO" --path /lego --accept-tos "${courriel[@]}" \
        --dns ovh --domains "$NOM" $action
    install -m 644 "lego/certificates/$NOM.crt" donnees/https/certificat.pem
    install -m 600 "lego/certificates/$NOM.key" donnees/https/cle.pem
    # Le conteneur tourne sous root : il lit la clé. Le serveur recharge le certificat de lui-même (toutes les 6 h).
    echo "Certificat de $NOM en place dans donnees/https."
}

minuterie() {
    local ligne="17 4 * * * $PWD/reseau-local.sh tout >> $PWD/reseau-local.log 2>&1"
    ( crontab -l 2>/dev/null | grep -v "reseau-local.sh" || true; echo "$ligne" ) | crontab -
    echo "Minuterie quotidienne installée (4 h 17)."
}

case "${1:-}" in
    cles) cles ;;
    adresse) adresse ;;
    certificat) certificat ;;
    tout) adresse; certificat ;;
    minuterie) minuterie ;;
    *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
