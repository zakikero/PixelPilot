# PixelPilot : guide d'installation de l'hôte vocal (Windows 11, GPU NVIDIA)

PixelPilot est l'hôte vocal de Sea Wolf Reborn. Il tourne sur un PC Windows, écoute le joueur par le micro du casque, comprend sa demande et lui répond à voix haute. Il peut aussi piloter la borne : lancer un jeu, revenir au menu, régler le volume ou la musique, changer la langue.

Tout s'exécute localement sur le PC, sans service infonuagique :

| Étape | Composant | Où |
| --- | --- | --- |
| Détection de la voix | Silero VAD | CPU |
| Transcription (STT) | Whisper `large-v3-turbo` (faster-whisper) | **GPU NVIDIA (CUDA)** |
| Réponse (LLM) | `llama3.2:3b` servi par Ollama | GPU NVIDIA |
| Synthèse vocale (TTS) | Kokoro | CPU |
| Liaison avec le casque | WebRTC (Pipecat SmallWebRTC), port 7860 | Réseau local |

PixelPilot s'exécute **directement sous Windows**, sans WSL ni machine virtuelle. Les bibliothèques CUDA nécessaires à Whisper (cuBLAS et cuDNN 9) sont installées automatiquement dans l'environnement Python : il n'est pas nécessaire d'installer le CUDA Toolkit.

---

## 1. Prérequis

| Élément | Exigence |
| --- | --- |
| Système | Windows 11 64 bits (Windows 10 64 bits devrait aussi fonctionner, mais n'a pas été vérifié par l'équipe) |
| Carte graphique | **GPU NVIDIA recommandé**, avec un pilote récent compatible CUDA 12. Prévoir au moins 6 Go de mémoire vidéo (8 Go recommandés) pour Whisper et le LLM ensemble. Sans GPU NVIDIA, utilisez le profil compact (section 8.2) : Whisper tourne alors sur le processeur, plus lentement. |
| Mémoire vive | 16 Go recommandés |
| Disque | Environ 15 Go libres (environnement Python avec les bibliothèques CUDA, modèles Whisper, Kokoro et `llama3.2:3b`) |
| Réseau | Le PC et le casque sur le **même réseau Wi-Fi privé** (pas un réseau invité ni public) |
| Internet | Seulement pour l'installation et le **premier** lancement (téléchargement des modèles). Ensuite, tout fonctionne hors ligne. |
| Droits | Un compte administrateur pour installer les logiciels et créer les règles du pare-feu |

Les commandes de ce guide se tapent dans **PowerShell** (menu Démarrer > « PowerShell »).

---

## 2. Vérifier la carte graphique

```powershell
nvidia-smi
```

La commande doit afficher le nom de votre carte NVIDIA et, en haut à droite, une ligne **CUDA Version: 12.x** (ou plus). Si la commande est introuvable ou affiche une version inférieure à 12, installez ou mettez à jour le pilote depuis [nvidia.com/drivers](https://www.nvidia.com/fr-fr/drivers/) (ou l'application NVIDIA), puis redémarrez le PC.

---

## 3. Installer les logiciels

### 3.1 Git

```powershell
winget install --id Git.Git -e
```

### 3.2 uv (gestionnaire Python)

uv installe lui-même la bonne version de Python et toutes les dépendances du projet.

```powershell
winget install --id astral-sh.uv -e
```

Si `winget` n'est pas disponible, utilisez l'installateur officiel :

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

**Fermez puis rouvrez PowerShell** pour que les commandes `git` et `uv` soient reconnues, puis vérifiez :

```powershell
git --version
uv --version
```

### 3.3 Ollama (serveur du LLM)

```powershell
winget install --id Ollama.Ollama -e
```

ou téléchargez l'installateur sur [ollama.com/download](https://ollama.com/download). Ollama se lance automatiquement en arrière-plan (icône du lama dans la zone de notification) et redémarre à chaque ouverture de session Windows. Il utilise le GPU NVIDIA automatiquement.

Téléchargez ensuite le modèle utilisé par PixelPilot (environ 2 Go) :

```powershell
ollama pull llama3.2:3b
ollama list          # llama3.2:3b doit apparaître
```

---

## 4. Récupérer et installer PixelPilot

### 4.1 Récupérer le code

Avec Git (si vous avez accès au dépôt) :

```powershell
cd $HOME
git clone https://gitlab.com/polytechnique-montr-al/log89xx/26-3/equipe-9/PixelPilot.git
cd PixelPilot
```

Si le projet vous a été remis sous forme d'archive `.zip`, extrayez-la (par exemple dans `C:\PixelPilot`) et ouvrez PowerShell dans ce dossier.

### 4.2 Installer les dépendances

Toutes les commandes suivantes se lancent depuis le dossier **`bot`** :

```powershell
cd bot
uv sync --locked --python 3.12
```

Cette commande télécharge Python 3.12 si nécessaire, crée l'environnement `bot\.venv` et installe les versions exactes du fichier `uv.lock`, y compris les bibliothèques CUDA 12 (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`). Comptez quelques minutes et quelques Go de téléchargement.

### 4.3 Vérifier la configuration

```powershell
uv run bot.py --check
```

Résultat attendu, à la fin :

```
Configuration is valid; Ollama model is available; default language=fr voice=ff_siwis
```

Si la commande signale qu'Ollama est injoignable ou que le modèle manque, voir la section 9.

---

## 5. Premier lancement

```powershell
uv run bot.py
```

Par défaut, PixelPilot :

- utilise le **profil standard** (Whisper `large-v3-turbo` sur le GPU, en INT8) ;
- écoute sur **toutes les interfaces réseau, port 7860** (c'est ce qu'attend le jeu) ;
- parle **français** par défaut. Le jeu envoie de toute façon la langue choisie dans ses paramètres, et l'hôte la suit automatiquement.

Si Windows demande d'autoriser Python sur le réseau, cochez **Réseaux privés** et acceptez.

**Au premier échange vocal**, PixelPilot télécharge les modèles Whisper et Kokoro (quelques centaines de Mo à quelques Go selon le modèle). La première réponse peut donc prendre du temps. Les lancements suivants utilisent les modèles en cache.

Laissez la fenêtre PowerShell ouverte : PixelPilot tourne tant qu'elle est ouverte. **Ctrl+C** pour l'arrêter.

### 5.1 Tester sans le casque (optionnel)

Dans un navigateur sur le PC, ouvrez [http://127.0.0.1:7860/client/](http://127.0.0.1:7860/client/), cliquez sur **Connect** et autorisez le micro. Demandez par exemple « Comment viser dans Sea Wolf Hunt ? ». Une réponse en français doit être prononcée.

**Déconnectez le navigateur avant de connecter le casque** : PixelPilot n'accepte qu'une seule conversation à la fois.

---

## 6. Ouvrir le pare-feu Windows au casque

Le casque doit pouvoir joindre le PC sur :

- **TCP 7860** : établissement de la connexion (signalisation WebRTC, `POST /api/offer`) ;
- **UDP** : le flux audio et les messages, sur des ports choisis à chaque connexion.

### 6.1 Mettre le réseau en mode « Privé »

**Paramètres** > **Réseau et Internet** > **Wi-Fi** (ou **Ethernet**) > votre réseau > **Type de profil réseau** : **Réseau privé**.

### 6.2 Trouver les adresses

- Adresse du PC : `ipconfig`, ligne **Adresse IPv4** de la carte Wi-Fi ou Ethernet active (par exemple `192.168.1.50`).
- Adresse du casque : dans le casque, **Paramètres** > **Wi-Fi** > votre réseau > détails (par exemple `192.168.1.60`).

### 6.3 Créer les deux règles

Dans **PowerShell lancé en administrateur** (clic droit > Exécuter en tant qu'administrateur), en remplaçant l'adresse du casque :

```powershell
$Quest = "192.168.1.60"   # adresse IPv4 du casque

New-NetFirewallRule -DisplayName "PixelPilot - signalisation (TCP 7860)" `
  -Direction Inbound -Protocol TCP -LocalPort 7860 `
  -RemoteAddress $Quest -Profile Private -Action Allow

New-NetFirewallRule -DisplayName "PixelPilot - audio WebRTC (UDP)" `
  -Direction Inbound -Protocol UDP -LocalPort 1024-65535 `
  -RemoteAddress $Quest -Profile Private -Action Allow
```

Ces règles n'ouvrent les ports qu'**au casque** et seulement sur un réseau privé. Si l'adresse du casque change souvent (attribution automatique par le routeur), remplacez `$Quest` par `LocalSubnet` pour autoriser tout le réseau local, ou réservez une adresse fixe au casque dans le routeur.

Pour retirer les règles plus tard :

```powershell
Remove-NetFirewallRule -DisplayName "PixelPilot - *"
```

---

## 7. Connecter le jeu

### 7.1 Avec le Meta Quest 3

1. Démarrez PixelPilot sur le PC (`uv run bot.py` dans `bot`).
2. Dans le jeu : menu des jeux > carte **Paramètres** > **Agent vocal**.
3. Choisissez **Quest vers laptop (LAN)**, entrez l'adresse IPv4 **du PC**, puis **Appliquer et connecter**.
4. En bas à droite du menu, l'état passe de **PRÉPARATION…** à **CONNECTÉ**. Côté PC, la console affiche `WebRTC client connected`, puis `Conversation ... is ready`.
5. Maintenez la **poignée droite** pour parler, relâchez pour envoyer.

L'adresse est enregistrée dans le casque. Il suffit de la changer si l'adresse du PC change.

### 7.2 Avec le jeu sur le même PC (sans casque)

Lancez `Sea Wolf Classic.exe` sur le même PC, puis **Paramètres** > **Agent vocal** > **Même ordinateur**. Maintenez **M** pour parler. Aucune règle de pare-feu n'est nécessaire dans ce cas.

---

## 8. Utilisation au quotidien

### 8.1 Démarrer PixelPilot en un double-clic

Créez un fichier `Demarrer-PixelPilot.bat` à la racine du dossier `PixelPilot` :

```bat
@echo off
cd /d "%~dp0bot"
uv run bot.py
pause
```

Ollama démarre déjà tout seul avec Windows. Avant une démonstration, lancez PixelPilot puis le jeu, et faites un premier échange pour charger les modèles en mémoire.

### 8.2 Options de lancement

| Commande | Effet |
| --- | --- |
| `uv run bot.py` | Profil standard (Whisper `large-v3-turbo` sur le GPU), port 7860 |
| `uv run bot.py --check` | Valide la configuration et la présence du modèle Ollama, puis quitte |
| `uv run bot.py --language en` | Langue par défaut anglaise (la langue envoyée par le jeu reste prioritaire) |
| `uv run bot.py --profile compact` | Whisper `base` sur le CPU : moins précis, utile si le GPU pose problème |
| `uv run bot.py --config C:\chemin\config.yaml` | Utilise un autre fichier de configuration |

Ne changez pas le port : le jeu se connecte toujours au port 7860.

### 8.3 Réglages utiles dans `bot\config.yaml`

| Clé | Rôle | Valeur livrée |
| --- | --- | --- |
| `language.default` | Langue par défaut (`fr` ou `en`) | `fr` |
| `whisper.model`, `whisper.device`, `whisper.compute_type` | Modèle de transcription et matériel | `large-v3-turbo`, `cuda`, `int8` |
| `ollama.model` | Modèle du LLM (à télécharger avec `ollama pull`) | `llama3.2:3b` |
| `ollama.system_instruction` et `game_knowledge` | Consignes de l'hôte et fiches des quatre jeux | |
| `vad.stop_secs`, `turns.speech_timeout_secs` | Pause qui marque la fin d'une phrase | `0.8` et `0.4` s |
| `history.max_user_turns`, `history.idle_reset_secs` | Mémoire courte de la conversation | 4 échanges, oubliés après 120 s |
| `logging.log_conversations` | Affiche le texte compris (`USER:`) et les réponses (`AGENT:`) dans la console | `true` |
| `wake.enabled` | Mot d'éveil (« hey Sea Wolf ») au lieu du bouton. Inutile avec le casque, dont le micro n'envoie le son que pendant l'appui sur la poignée | `false` |

En production (démonstration au client, borne), mettez `logging.log_conversations: false` : l'exigence 4.6.1 du SRS interdit d'afficher le texte des échanges dans la console. Après une modification, relancez PixelPilot (et `uv run bot.py --check` pour valider le fichier).

Les réglages propres à un PC peuvent aussi aller dans un fichier `bot\.env` (copie de `bot\.env.example`) : `PIXELPILOT_PROFILE`, `PIXELPILOT_LANGUAGE`, `OLLAMA_BASE_URL`, `LOG_LEVEL`.

### 8.4 Mettre à jour

```powershell
cd $HOME\PixelPilot
git pull
cd bot
uv sync --locked --python 3.12
uv run bot.py --check
```

---

## 9. Dépannage

| Symptôme | Cause probable et solution |
| --- | --- |
| `--check` : Ollama injoignable | Ollama n'est pas lancé. Ouvrez l'application Ollama (ou lancez `ollama serve` dans une autre fenêtre), puis réessayez. |
| `--check` : `Ollama model 'llama3.2:3b' is missing` | Lancez `ollama pull llama3.2:3b`. Le nom doit être identique à `ollama.model` dans `config.yaml`. |
| Erreur au premier échange mentionnant `cublas64_12.dll`, `cudnn64_9.dll` ou CUDA | Relancez `uv sync --locked --python 3.12` dans `bot`, puis vérifiez `nvidia-smi` (CUDA 12 ou plus). En dépannage, `uv run bot.py --profile compact` fait tourner Whisper sur le CPU. |
| Le casque reste sur **PRÉPARATION…** ou **RECONNEXION…** | Vérifiez dans l'ordre : PixelPilot est lancé ; l'adresse entrée dans le jeu est celle **du PC** ; le réseau est en mode **Privé** ; les deux règles de pare-feu existent avec la bonne adresse du casque ; le Wi-Fi n'est pas un réseau invité (isolation des clients). |
| La console affiche `PixelPilot is busy` | Une autre conversation est ouverte (navigateur ou autre appareil). Fermez-la : une seule session à la fois. |
| `address already in use` sur le port 7860 | Une autre instance de PixelPilot tourne déjà. Fermez l'autre fenêtre PowerShell. |
| La première réponse est très lente | Normal au premier lancement (téléchargement et chargement des modèles). Faites un échange de test avant de jouer. |
| L'hôte comprend mal dans le bruit | Parlez près du casque en maintenant la poignée pendant toute la phrase. Le dépôt contient aussi des réglages de filtrage audio (`docs/NOISY_SPEECH.md`). |
| La réponse n'est pas dans la bonne langue | Vérifiez la langue choisie dans les paramètres du jeu, ou dites « Parle français » / « Speak English ». |

Pour signaler un problème, joignez les lignes de la console autour de l'erreur : chaque conversation y a un identifiant (`session_id`), et les échanges `USER:` / `AGENT:` sont affichés si la journalisation est active.

---

## Annexe : déploiement sur un hôte Linux avec Docker

Le dépôt contient aussi une image Docker (`compose.yaml`, et `compose.gpu.yaml` pour donner le GPU NVIDIA au conteneur). Cette variante vise un serveur **Linux** avec le NVIDIA Container Toolkit et un réseau en mode `host` ; elle n'est pas nécessaire sous Windows. Voir `docs/DOCKER.md` dans le dépôt PixelPilot.
