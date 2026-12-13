"""Lance Speech-to-Phrase dans son conteneur en lisant le jeton de Home Assistant dans l'environnement.

Le programme n'accepte le jeton qu'en argument, où tout utilisateur de la machine le lirait avec ps. Ici l'argument
est posé dans le processus déjà lancé. Apprentissage des phrases au démarrage, puis une fois par jour."""
import os
import runpy
import sys


def arguments(env):
    jeton = env.get("HA_TOKEN", "").strip()
    if not jeton:
        sys.exit("HA_TOKEN absent : lancer saisir-cles.sh")
    return ["speech_to_phrase", "--uri", "tcp://0.0.0.0:10300", "--models-dir", "/models", "--train-dir", "/train",
            "--tools-dir", "./tools", "--hass-token", jeton, "--hass-websocket-uri", env["HA_WEBSOCKET"],
            "--retrain-on-start", "--retrain-seconds", "86400"]


if __name__ == "__main__":
    sys.argv = arguments(os.environ)
    sys.path.insert(0, os.getcwd())
    runpy.run_module("speech_to_phrase", run_name="__main__", alter_sys=True)
