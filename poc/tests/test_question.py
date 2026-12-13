"""Commandes à question de commandes.yaml (appli 0.58.0) : le serveur ignore « oui » et « non » (0.63.1)."""
from dictionnaire import Dictionnaire

YAML = """
commandes:
  - phrases: ["je lance des draps"]
    question: true
    action: {service: script.turn_on, entity_id: script.preparer, variables: {programme: draps}}
    reponse: "Je lance ?"
  - phrases: ["oui", "non"]
    apres_question: true
    action: {service: script.turn_on, entity_id: script.confirmer}
"""


def test_le_serveur_ignore_les_reponses_a_une_question(tmp_path):
    fichier = tmp_path / "commandes.yaml"
    fichier.write_text(YAML, encoding="utf-8")
    d = Dictionnaire(fichier, tmp_path / "apprises.yaml")
    actions, reponse, _ = d.chercher("Je lance des draps.")
    assert actions == [{"service": "script.turn_on", "entity_id": "script.preparer", "variables": {"programme": "draps"}}]
    assert reponse == "Je lance ?"
    assert d.chercher("oui") is None
    assert d.chercher("non") is None
