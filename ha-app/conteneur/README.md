# Assistant à côté d'un Home Assistant en conteneur

Pour un Home Assistant installé avec Docker, sans superviseur, donc sans boutique d'applis. Trois conteneurs :
l'assistant, Piper (la voix) et Speech-to-Phrase (les phrases connues de Home Assistant). Seul le port chiffré 8766 est
publié. Le mot de réveil se guette sur la tablette, aucun openWakeWord n'est installé ici.

Il faut Docker avec Compose, environ 3 Go de disque et 1 Go de mémoire libre. `reseau.ssh_ha` de `maison.json` désigne
la machine, `reseau.ha_url` vaut `http://host.docker.internal:8123`.

1. Depuis le PC : `ASSISTANT_VOCAL_CONFIG=<configuration> bash ha-app/conteneur/installer.sh`
2. Dans Home Assistant : votre profil, onglet Sécurité, créer un jeton d'accès longue durée.
3. Sur la machine, dans un vrai terminal : `~/assistant-vocal/saisir-cles.sh`. Les clés restent sur la machine, dans
   deux fichiers lisibles par leur seul propriétaire. Sans clé Anthropic, seules les commandes connues marchent.
4. Premier appareil : l'écran Appareils et accès demande un code, lisible par `docker logs assistant-vocal`.

Au premier démarrage, Piper et Speech-to-Phrase téléchargent leurs modèles. Pour mettre à jour, relancer l'étape 1.
Pour tout arrêter : `cd ~/assistant-vocal && docker compose down`, les données restent.

Sur un petit processeur, une voix légère répond deux fois plus vite : ajouter `VOIX=fr_FR-siwis-low` au fichier `.env` de la
machine (mesuré sur un Atom à deux cœurs : 1,3 s par phrase au lieu de 2,7). `FUSEAU` s'y règle aussi.

Limites : pas de page d'administration (elle ne fait confiance qu'au relais du superviseur), pas de client web.
