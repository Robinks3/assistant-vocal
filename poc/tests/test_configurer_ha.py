"""Transfert du dictionnaire dans Home Assistant (ha-app/configurer-ha.py)."""
import importlib.util
from pathlib import Path

CHEMIN = Path(__file__).resolve().parents[2] / "ha-app" / "configurer-ha.py"
_spec = importlib.util.spec_from_file_location("configurer_ha_teste", CHEMIN)
C = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(C)


def test_emplacement_dont_la_valeur_est_un_nombre():
    """0.65.0 : une consigne de température (19.5) faisait planter le script."""
    donnees = {"emplacements": {"degre": {"dix-neuf et demi": 19.5, "vingt": 20}},
               "commandes": [{"phrases": ["règle la clim à {degre}"], "reponse": "Consigne réglée.",
                              "action": {"service": "climate.set_temperature", "entity_id": "light.salon_plafond",
                                         "temperature": "{degre}"}}]}
    sortie = C.declencheurs(donnees, [])
    assert [a[0]["temperature"] for _, a, _ in sortie] == ["19.5", "20"]
    assert sortie[0][0] == ["règle la clim à (dix-neuf et demi)"]


def test_emplacement_dans_une_liste():
    donnees = {"emplacements": {"couleur": {"bleu": 220}},
               "commandes": [{"phrases": ["lampe en {couleur}"],
                              "action": {"service": "light.turn_on", "entity_id": "light.salon_plafond",
                                         "hs_color": ["{couleur}", 100]}}]}
    (_, actions, _), = C.declencheurs(donnees, [])
    assert actions == [{"service": "light.turn_on", "entity_id": "light.salon_plafond", "hs_color": ["220", 100]}]


def test_commande_calculee_par_le_serveur_et_phrase_apres_question():
    """0.65.0 : « plus chaud » n'a pas de service, la phrase est apprise sans action."""
    donnees = {"commandes": [
        {"phrases": ["plus chaud"], "action": {"dynamique": "kelvin_pas", "entity_id": "light.salon_plafond", "pas": -500},
         "reponse": "C'est plus chaud."},
        {"phrases": ["non"], "apres_question": True, "action": {"service": "light.turn_off", "entity_id": "light.salon_plafond"}}]}
    auto = C.automatisation(C.declencheurs(donnees, []))
    assert [t["command"] for t in auto["triggers"]] == [["plus chaud"]]
    sequence = auto["actions"][0]["choose"][0]["sequence"]
    assert [list(s) for s in sequence] == [["set_conversation_response"]]
    assert "C'est plus chaud." not in sequence[0].values()
