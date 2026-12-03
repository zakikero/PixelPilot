# Sea Wolf Reborn : guide du développeur

Ce guide s'adresse à quiconque doit reprendre, corriger ou faire évoluer Sea Wolf Reborn. Il décrit l'architecture des deux dépôts, la mise en place de l'environnement de développement, le protocole qui relie le casque à l'hôte vocal, les tests et les recettes pour les modifications les plus courantes.

Pour installer le produit sans le modifier, voir plutôt `GUIDE_INSTALLATION_JOUEUR.md` et `GUIDE_INSTALLATION_PIXELPILOT.md`. Le document d'architecture logicielle (vues des cas d'utilisation, logique, processus et déploiement) complète ce guide.

---

## 1. Vue d'ensemble

Sea Wolf Reborn modernise la borne d'arcade Sea Wolf (Midway, 1976) en application de réalité mixte et virtuelle pour Meta Quest 3, avec un hôte vocal local propulsé par un LLM. Le système est réparti sur **deux appareils** et **deux dépôts** :

| | Client (casque) | Hôte vocal (PC) |
| --- | --- | --- |
| Dépôt | `sea-wolf-classic` | `PixelPilot` |
| Langage | C# (Unity 6) | Python 3.11 à 3.13 |
| Exécution | APK autonome sur Meta Quest 3 (ou exécutable Windows sans casque) | PC Windows 11, de préférence avec GPU NVIDIA (exécution native, sans WSL) |
| Rôle | Salle d'arcade, borne, périscope, menu, 4 jeux, client vocal | Chaîne vocale : VAD, STT, LLM, TTS ; pilotage de la borne |

```mermaid
flowchart LR
    subgraph Quest["Meta Quest 3 : SeaWolf-Quest3.apk (Unity)"]
        L[Launcher<br/>hub, périscope, menu, paramètres]
        J[Jeux<br/>Classic, Reborn, Escape, Hunt]
        V[ClientVocal<br/>SeaWolf.Voice]
        S[Services<br/>Commun, Persistance, EntreesXR]
        J --> L
        L <--> V
        L --> S
        J --> S
        V --> S
    end
    subgraph PC["PC Windows 11 + GPU NVIDIA"]
        P[PixelPilot<br/>Pipecat : VAD, Whisper, LLM, Kokoro]
        O[(Ollama<br/>llama3.2:3b)]
        P -- "HTTP localhost:11434" --> O
    end
    V <-- "WebRTC sur le LAN :<br/>POST /api/offer (TCP 7860)<br/>audio Opus + messages RTVI (UDP)" --> P
```

Points clés :

- **Le jeu ne dépend jamais du PC.** Le rendu, le suivi XR et les jeux tournent sur le casque. Si l'hôte vocal est absent, tout fonctionne sauf la voix, et le client vocal retente la connexion en arrière-plan.
- **Aucune dépendance de compilation entre les deux dépôts.** Ils partagent seulement un **contrat de protocole** (section 5), implémenté des deux côtés et vérifié par des cas de test communs.
- **Tout est local** : aucun service infonuagique, aucun serveur STUN public. Internet sert seulement à installer les dépendances et à télécharger les modèles une première fois.

---

## 2. Environnement de développement

### 2.1 Client Unity (`sea-wolf-classic`)

| Outil | Version / détail |
| --- | --- |
| Unity | **6000.6.0f1** (Unity 6.6), voir `ProjectSettings/ProjectVersion.txt` |
| Modules Unity Hub | Android Build Support (OpenJDK, Android SDK et NDK), Windows Build Support |
| Rendu | URP 17.6 |
| XR | OpenXR 1.18, Unity OpenXR Meta 2.6.1, Meta XR Core SDK 207, XR Interaction Toolkit 3.6.1, XR Core Utils 2.6 |
| Entrées | Input System 1.20 |
| Voix | **Unity WebRTC 3.0.0**, Newtonsoft Json 3.2.2 |
| Android | API minimale 32, cible 34, ARM64, IL2CPP |
| IDE | Rider ou Visual Studio (paquets IDE déjà présents dans `Packages/manifest.json`) |
| Test au casque depuis l'éditeur | Meta Horizon Link (Quest Link) ou Air Link |

Le fichier `.gitattributes` déclare Git LFS pour les ressources binaires (modèles 3D, textures, sons). Installez Git LFS avant de cloner, et faites `git lfs pull` si des ressources semblent manquantes.

### 2.2 Hôte vocal (`PixelPilot`)

| Outil | Version / détail |
| --- | --- |
| Python | 3.11 à 3.13 (3.12 recommandé), installé par uv |
| uv | gestionnaire de dépendances ; `bot/uv.lock` fige toutes les versions |
| Pipecat | `pipecat-ai` **1.12.0** (extras `kokoro`, `openai`, `runner`, `silero`, `webrtc`, `whisper`) |
| Ollama | serveur local, modèle `llama3.2:3b` |
| GPU | NVIDIA, pilote compatible CUDA 12. cuBLAS 12 et cuDNN 9 sont des dépendances Python (roues `nvidia-*`) pour Linux x86-64 **et** Windows AMD64 |
| Outils qualité | `ruff` (lint et format, lignes de 100 caractères), `pyright` |

Installation de développement (depuis `PixelPilot/bot`) :

```powershell
uv sync --locked --python 3.12
ollama pull llama3.2:3b
uv run bot.py --check
```

Les extras optionnels `local` (micro et haut-parleurs du PC, RNNoise) et `isolation` (isolation d'un locuteur avec VoxLock) ne servent pas avec le casque. `uv sync --locked --python 3.12 --extra local --extra isolation` les installe pour les tests audio (PortAudio requis sous Linux).

Le guide `GUIDE_INSTALLATION_PIXELPILOT.md` détaille l'installation complète sous Windows, y compris le pare-feu.

### 2.3 Boucle de développement habituelle

1. Lancer l'hôte vocal sur le poste : `uv run bot.py` dans `PixelPilot/bot`.
2. Dans Unity, choisir **SeaWolf > Voice > Connection Mode > Same Computer**.
3. Ouvrir la scène `Assets/Scenes/Hub_Arcade.unity` et lancer le Play Mode :
   - avec un casque branché par Link : expérience XR complète ;
   - sans casque : la tête est simulée (clic droit + souris pour regarder, ZQSD ou WASD pour se déplacer, A / E pour descendre et monter, Maj pour accélérer) ;
   - **M** maintenu remplace la poignée droite pour parler.
4. Pour tester un jeu seul au clavier, ouvrir sa scène directement : l'option **Arcade > Jeux : tester au clavier sans casque** (activée par défaut) l'affiche en plein écran dans la Game view sans démarrer le casque.

Le rechargement du domaine est désactivé en Play Mode. Toute classe qui garde un état statique doit le réinitialiser avec une méthode `[RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]` (voir `ArcadeGameManager.ResetStatics`).

---

## 3. Architecture du client Unity

### 3.1 Arborescence

```
sea-wolf-classic/
├── Assets/
│   ├── Scenes/                  Hub_Arcade, PeriscopeView, Periscope_Menu, Seawolf_Classic,
│   │                            Seawolf_Remastered (Reborn), SeawolfEscape/*, SeaWolf_Hunt
│   ├── Scripts/                 Launcher, services, Sea Wolf Classic (racine du dossier)
│   │   ├── remastered/          Sea Wolf Reborn
│   │   ├── SeawolfEscape/       Sea Wolf Escape
│   │   ├── Voice/               Client vocal (namespace SeaWolf.Voice)
│   │   └── Editor/              Outils d'éditeur (test au clavier, multi-pass)
│   ├── SeaWolfHunt/Scripts/     Sea Wolf Hunt (Fish/, Submarine/, Editor/)
│   ├── Arcade/Games/            Fiches GameEntry des 4 jeux + catalogue
│   ├── Resources/Voice/         PipecatClientConfig.asset (connexion vocale par défaut)
│   ├── Editor/                  Build APK, politique de build vocale, validations
│   └── Plugins/Android/         AndroidManifest.xml
├── Docs/                        Notes techniques (voix, réseau, CI de l'APK)
├── Tools/VoiceValidation/       Tests d'interopérabilité WebRTC hors projet
├── ci/                          Scripts de build de l'APK en conteneur
└── Packages/manifest.json       Dépendances Unity
```

Tout le code de jeu est compilé dans **un seul assembly** (`Assembly-CSharp`), dans l'espace de noms global, sauf le client vocal (`SeaWolf.Voice`). Les « paquetages » ci-dessous sont des regroupements logiques par dossier et par responsabilité ; respecter leurs dépendances est une convention, pas une contrainte du compilateur.

### 3.2 Paquetages logiques

| Paquetage | Classes principales | Rôle |
| --- | --- | --- |
| Launcher::Arcade | `HubSetup`, `HubModeMenu`, `HubMode`, `ARCabinetPlacement`, `CabinetPlacer`, `VRLocomotion`, `MixedRealityOcclusion` | Choix réalité mixte ou virtuelle, placement de la borne, déplacement en RV |
| Launcher::Periscope | `PeriscopeTrigger`, `PeriscopeView`, `PeriscopeScreen`, `PeriscopeLens`, `XRViewAligner`, `DesktopHeadSimulator`, `FlatScreenFallback` | Entrée dans le périscope, scène hôte, écran commun à tous les contenus |
| Launcher::Menu | `ArcadeMenuUI`, `GameCarouselCard`, `GameCatalog`, `GameEntry` | Carrousel des jeux, fiches et catalogue (ScriptableObject) |
| Launcher::Parametres | `ArcadeSettingsPanel` | Volume général, musique, langue, adresse de l'agent vocal |
| Launcher::Navigation | `ArcadeGameManager`, `ScreenFader`, `ReturnToArcade`, `ArcadePause`, `IArcadeGameSession` | Jeu sélectionné, transitions de scène, retour et pause commune |
| Jeux::Classic | `GameTimer`, `GameScore`, `WeaponController`, `Projectile`, `ShipSpawner`, `TargetShip`, `MineSpawner` | Recréation de 1976 |
| Jeux::Reborn | `GameManagerRemastered`, `RebornMenus`, `FireController`, `PeriscopeController`, `ShipSpawnerRemastered`, `EnvironmentController`, `EnemyTorpedo` | Version 3D, modes chronométré et infini |
| Jeux::Escape | `EscapeGameFlow`, `EscapeSubmarine`, `EscapePlayerInput`, `EscapeObstacleSpawner`, `EscapeScore`, `EscapeHud` | Course d'esquive |
| Jeux::Hunt | `HuntGameManager`, `HandsController`, `HarpoonController`, `TorpedoController`, `FishSpawner`, `SubmarineSpawner`, `HuntSonar`, `HuntLeaderboard`, `ITorpedoTarget` | Réalité virtuelle à 360 degrés |
| ClientVocal | `PipecatVoiceClient`, `PipecatMicrophone`, `PipecatVoiceInput`, `PipecatProtocol`, `PipecatVoiceCommands`, `PipecatLanguageSync`, `PipecatPlayerContextPublisher`, `PipecatClientConfig`, `PipecatVoiceBootstrap` | Client WebRTC et RTVI de l'hôte vocal |
| Services::Commun | `Loc`, `HubUI`, `OceanUI`, `ScenePermission` | Traduction français / anglais, styles d'interface |
| Services::Persistance | `ArcadeSettings`, `ArcadeLeaderboard` | Réglages (PlayerPrefs) et classements JSON |
| Services::EntreesXR | `ArcadeInputBindings`, `XRPresence` | Liaisons d'entrées uniques pour Quest, clavier et manette ; détection du casque |

### 3.3 Parcours des scènes

```mermaid
flowchart LR
    H[Hub_Arcade<br/>choix RM / RV, borne] -- "PeriscopeTrigger<br/>(regarder dedans ou A)" --> PV[PeriscopeView<br/>scène hôte, XR Origin unique]
    PV -- "additif" --> M[Periscope_Menu]
    M -- "ScreenFader.LoadSceneWithFade" --> G[Classic / Reborn / Escape<br/>affichés sur l'écran du périscope]
    M -- "jeu immersif" --> HU[SeaWolf_Hunt<br/>chargé seul]
    G -- "B / Y / Menu" --> M
    HU -- "B / Y / Menu" --> M
    M -- "B / Y" --> H
```

- `PeriscopeView` est la **scène hôte** du périscope. Le menu et les jeux 2D y sont chargés **en additif** comme « contenu ». Chaque scène de contenu garde son propre XR Origin pour rester jouable seule ; il est désactivé au chargement dans le périscope.
- Les jeux rendent leur image dans une RenderTexture affichée sur `PeriscopeScreen`. `GameEntry.screenFilter` et `GameEntry.screenScale` règlent le filtre et la taille de l'écran par jeu.
- Un jeu marqué `immersive` dans sa fiche (Hunt) est chargé seul, hors du périscope.
- Tous les changements de scène passent par `ScreenFader.LoadSceneWithFade`. Tant que le périscope est ouvert, l'appel est redirigé vers `PeriscopeView`.
- `ArcadeGameManager` est un singleton conservé entre les scènes (`DontDestroyOnLoad`). Il garde le catalogue et le dernier jeu choisi (PlayerPrefs `Arcade.SelectedScene`).

### 3.4 Gestion des jeux

- **Catalogue** : `GameCatalog` (ScriptableObject) liste les `GameEntry` : `gameTitle`, `gameId` (identifiant stable partagé avec l'hôte vocal), `sceneName`, `description`, vignette, `controls`, `highScoreKey`, `screenFilter`, `screenScale`, `immersive`.
- **Pause et retour** : chaque gestionnaire de jeu réalise `IArcadeGameSession` (`bool IsGameInProgress`). `ReturnToArcade` lit cet état : pendant une partie, le bouton retour ouvre `ArcadePause` (temps figé, sons en pause, entrées coupées, confirmation) ; sinon il revient directement au menu.
- **Entrées** : toutes les actions passent par `ArcadeInputBindings`, qui crée des `InputAction` avec les liaisons Quest (usages OpenXR, valables pour tous les profils de manettes), clavier et manette. **La poignée droite est réservée au micro** : ne l'utilisez dans aucun jeu.
- **Textes** : `Loc.T(fr, en)` pour un texte construit en code, `Loc.Tr(texte)` pour un texte de la table. La langue vient d'`ArcadeSettings`.

### 3.5 Persistance

| Donnée | Stockage | Clé ou fichier |
| --- | --- | --- |
| Volume général, musique, langue | PlayerPrefs (`ArcadeSettings`) | `Arcade.MasterVolume`, `Arcade.MusicVolume`, `Arcade.Language` |
| Dernier jeu choisi | PlayerPrefs | `Arcade.SelectedScene` |
| Records affichés sur les cartes | PlayerPrefs | `SeaWolf.HighScore`, `SeaWolfRemastered.HighScore`, `SeaWolfRemastered.HighScore.Infinite`, `SeawolfEscape.HighScore`, `SeaWolf.Hunt.HighScore` |
| Classements (initiales + score) | JSON dans `Application.persistentDataPath`, écriture atomique (fichier temporaire puis remplacement) | `seawolf_remastered_leaderboard.json`, `seawolf_remastered_infinite_leaderboard.json`, `sea_wolf_escape_scores.json`, `sea_wolf_hunt_scores.json` |
| Connexion vocale de l'appareil | JSON | `pipecat-client.json` (dans `persistentDataPath`) |

### 3.6 Client vocal (`Assets/Scripts/Voice`)

- `PipecatVoiceBootstrap` installe le service vocal dans **toutes** les scènes de lancement (y compris un Play direct dans l'éditeur) : `PipecatVoiceClient`, `PipecatMicrophone`, `PipecatVoiceInput`, `PipecatPlayerContextPublisher` et l'indicateur d'écoute.
- `PipecatVoiceClient` gère la connexion : offre SDP par `UnityWebRequest` (`POST /api/offer`), `RTCPeerConnection` et canal de données ordonné `chat` (Unity WebRTC), envoi de `client-ready`, attente de `bot-ready`, pings, et reconnexion avec un délai croissant (plafonné par `retryMaxDelaySeconds`, 30 s par défaut).
- `PipecatMicrophone` capte le micro et **coupe réellement** l'envoi d'échantillons quand la poignée est relâchée (le simple message `trackStatus` ne suffit pas).
- `PipecatVoiceCommands` exécute les commandes de l'hôte (liste fermée, section 5.3) et renvoie un résultat.
- `PipecatPlayerContextPublisher` observe les scènes réellement chargées et publie l'emplacement du joueur (lanceur ou jeu en cours).
- `PipecatLanguageSync` et `PipecatVoiceLanguageRequests` synchronisent la langue enregistrée de la borne avec celle de l'hôte.

**Configuration de connexion.** `Assets/Resources/Voice/PipecatClientConfig.asset` donne la valeur par défaut (**Same Computer**, `http://127.0.0.1:7860`). Sur un appareil, le choix fait dans **Paramètres > Agent vocal** est enregistré dans `pipecat-client.json` et prend le dessus. Le menu **SeaWolf > Voice** de l'éditeur permet de changer le mode, d'ouvrir ou de recharger la configuration d'exécution et de copier le chemin de la configuration sur le Quest.

**HTTP seulement en build de développement.** La liaison vocale utilise HTTP sur le réseau local. `PipecatVoiceBuildPolicy` fait **échouer tout build qui n'est pas en mode Development** avec ces modes de connexion, et n'autorise le trafic en clair sur Android qu'en développement. Une version publique demanderait une conception HTTPS distincte.

---

## 4. Architecture de l'hôte vocal (`PixelPilot`)

### 4.1 Arborescence

```
PixelPilot/
├── bot/
│   ├── bot.py                   Point d'entrée (expose main() et bot() pour le runner Pipecat)
│   ├── config.yaml              Configuration partagée : modèles, langues, audio, connaissances des jeux
│   ├── pixelpilot/              Code de l'application (voir 4.2)
│   ├── tests/                   Tests unitaires (unittest)
│   ├── verify_*.py              Vérifications de bout en bout contre un serveur en marche
│   ├── pyproject.toml, uv.lock  Dépendances
│   └── Dockerfile
├── docs/                        SETUP, DOCKER, UNITY_CLIENT, protocoles de langue et de contexte
├── compose.yaml, compose.gpu.yaml
├── deploy/pixelpilot.service    Service systemd optionnel (mode audio local sous Linux)
├── .gitlab-ci.yml               Publication de l'image Docker (branche main)
└── .github/workflows/checks.yml Lint, format, tests et types (Python 3.11 à 3.13)
```

### 4.2 Modules

| Paquetage logique | Modules | Rôle |
| --- | --- | --- |
| Demarrage | `bot.py`, `cli.py`, `session_guard.py` | Arguments, transport SmallWebRTC (ou audio local), une seule session admise à la fois |
| Configuration | `settings.py`, `localization.py`, `prompts.py`, `game_catalog.py` | Validation de `config.yaml` (Pydantic, `BotSettings`), profils de langue, consignes système, identifiants des jeux |
| PipelineVocal | `voice_pipeline.py`, `services.py`, `language_control.py`, `audio_filters.py`, `follow_up_filter.py`, `pronunciation.py`, `history.py`, `conversation_logging.py`, `cuda_libraries.py`, `local_audio.py` | Assemblage et exécution de la chaîne vocale |
| ControleBorne | `arcade_tools.py`, `player_context.py`, `session_prompt.py`, `language_requests.py` | Outils du LLM, pont de commandes vers Unity, contexte du joueur, demandes de langue |

### 4.3 La chaîne vocale

`voice_pipeline._create_pipeline` assemble une session dans cet ordre :

```mermaid
flowchart LR
    A[transport.input<br/>SmallWebRTC] --> B[VADProcessor<br/>Silero]
    B --> C[LanguageInputGate]
    C --> D[ThreadedWhisperSTTService<br/>faster-whisper]
    D --> E[agrégateur utilisateur]
    E --> F[BoundedOllamaLLMService<br/>Ollama]
    F --> G[FollowUpQuestionFilter]
    G --> H[KokoroTTSService]
    H --> I[transport.output]
    I --> K[agrégateur assistant]
```

- **`ThreadedWhisperSTTService`** (hérite de `WhisperSTTService` de Pipecat) transcrit dans un fil d'exécution séparé, par segments délimités par la VAD. `cuda_libraries.preload_cuda_libraries()` charge cuBLAS et cuDNN depuis les roues Python (`RTLD_GLOBAL` sous Linux, `os.add_dll_directory` et `PATH` sous Windows).
- **`BoundedOllamaLLMService`** (hérite d'`OLLamaLLMService`) borne l'historique (`history.*`), réutilise le préfixe de prompt entre les tours, injecte le contexte du joueur (`SessionPromptState`) et la consigne de langue, et décide d'offrir ou non les outils (`offer_tools`).
- **Filet de sécurité des actions** : un petit modèle annonce parfois « je lance le jeu » sans appeler l'outil. `arcade_tools` contient un analyseur déterministe : une demande claire est exécutée quand même (`rescue_action`), une action annoncée mais non faite est remplacée par « pas compris » (`claims_action`), et les mots du joueur l'emportent sur des arguments contradictoires du modèle.
- **`FollowUpQuestionFilter`** coupe les questions de relance superflues. **`respell_for_tts`** corrige la prononciation des titres anglais par la voix française.
- **`RuntimeLanguageController`** change la langue de toute la session (Whisper, consigne du LLM, voix Kokoro) après le tour en cours, sans reconnexion.
- **Démarrage d'une session** : `check_ollama` vérifie le modèle, `warm_ollama` le charge pendant que Whisper, Kokoro et la VAD s'initialisent, puis `PipelineWorker` démarre (pulsations, délais de mise en place, annulation propre si le client se déconnecte en cours de chargement).

### 4.4 Configuration

`bot/config.yaml` est validé au démarrage par `settings.load_config()`. Une erreur indique le champ fautif. Les variables d'environnement (ou `bot/.env`) peuvent remplacer : `PIXELPILOT_PROFILE` (`standard` ou `compact`), `PIXELPILOT_LANGUAGE`, `OLLAMA_BASE_URL`, `LOG_LEVEL`, `PIPECAT_ICE_SERVERS`.

| Profil | Whisper | Usage |
| --- | --- | --- |
| `standard` (défaut) | `large-v3-turbo`, CUDA, INT8 | PC avec GPU NVIDIA |
| `compact` | `base`, CPU, INT8 | Dépannage ou poste sans GPU NVIDIA |

Les fiches `game_knowledge` de `config.yaml` sont ajoutées à la consigne système. Elles doivent rester cohérentes avec les jeux réels (voir la section 9).

### 4.5 Journaux

`loguru` écrit dans la console. Chaque conversation porte un `session_id`. Avec `logging.log_conversations: true` (valeur livrée, à mettre à `false` en production selon l'exigence 4.6.1 du SRS), le texte reconnu (`USER:`) et les réponses (`AGENT:`) sont affichés ; avec `logging.metrics: true` et `LOG_LEVEL=DEBUG`, les métriques des services aussi. Les commandes envoyées à la borne et leurs résultats sont journalisés (`Arcade command ...`).

---

## 5. Protocole entre le casque et l'hôte vocal

Versions de référence : **Pipecat 1.12.0**, **RTVI 2.1.0**. Les documents détaillés sont dans `PixelPilot/docs/` (`UNITY_CLIENT.md`, `UNITY_RUNTIME_LANGUAGE.md`, `PLAYER_CONTEXT_IMPROVEMENT/README.md`).

### 5.1 Connexion

1. Unity crée une `RTCPeerConnection` avec l'audio en **premier transceiver** et un canal de données ordonné `chat`, puis envoie l'offre SDP complète par `POST http://<hôte>:7860/api/offer` avec `pc_id: null`, `restart_pc: false` et, en option, `request_data.language` (`fr` ou `en`).
2. La réponse contient le SDP et le `pc_id`. Le trickle ICE (`PATCH /api/offer`) est possible mais inutile sur un LAN.
3. Une fois le canal ouvert, Unity envoie `client-ready` (avec `about.library`), puis attend `bot-ready`. La connexion n'est considérée prête qu'avec ICE connecté, canal ouvert, `bot-ready` reçu et micro utilisable.
4. Unity envoie `ping: ...` environ chaque seconde ; l'absence de pings aide à détecter les déconnexions.
5. Une seule session est admise : un second client reçoit un message `pixelpilot` / `busy` et est déconnecté.

### 5.2 Familles de messages

| Message | Sens | Rôle |
| --- | --- | --- |
| `client-ready` / `bot-ready` | Unity → hôte / hôte → Unity | Ouverture de la session RTVI |
| `seawolf-command` (server-message) | hôte → Unity | Commande de la borne, avec `id` et `action` |
| `seawolf-command-result` (client-message) | Unity → hôte | Résultat corrélé (`id`, `ok`, `message`, et `status`, `language`, `settings_revision` pour la langue) |
| `player-context-capabilities` | Unity → hôte | Négociation des extensions `player-context-v1` et `voice-language-request-v1` |
| `set-player-context` / `get-player-context` | Unity → hôte | Emplacement observé du joueur (`unknown`, `launcher`, `transitioning`, `in_game` + `game_id`), avec époque et révision |
| `set-language` / `get-language` | Unity → hôte | Changement de langue de toute la session sans reconnexion |
| `voice-language-result` | Unity → hôte | Fin d'une demande de langue faite à la voix (`applied`, `failed`, `superseded`) |
| `signalling` / `trackStatus` | Unity → hôte | Signalement de la sourdine (informatif ; le client coupe lui-même le micro) |

Les identifiants de jeu sont **stables et partagés** : `sea_wolf_classic`, `sea_wolf_reborn`, `sea_wolf_escape`, `sea_wolf_hunt` (`GameEntry.gameId` côté Unity, `game_catalog.py` côté Python).

### 5.3 Outils du LLM et actions de la borne

| Outil (LLM) | Arguments | Action envoyée à Unity | Exécution dans `PipecatVoiceCommands` |
| --- | --- | --- | --- |
| `lancer_jeu` | `jeu` : un identifiant de jeu ou `menu` | `launch_game` (titre du jeu) ou `open_menu` | Vérifie le catalogue et la présence de la scène dans le build, puis charge la scène avec un fondu |
| `regler_volume` | `action` : `regler`, `monter`, `baisser`, `couper` ; `niveau` : 0 à 100 | `set_volume` (`mode`, `level`) | Volume général (`AudioListener.volume`) |
| `regler_musique` | idem | `set_music_volume` | Volume des musiques seulement |
| `changer_langue` | `language` : `fr` ou `en` | `set_language` | Enregistre la langue de la borne, puis synchronise l'hôte |

`ArcadeBridge` envoie la commande et attend le résultat au plus `arcade.command_timeout_secs` (4 s). **L'hôte ne confirme une action à voix haute qu'après un résultat `ok` de Unity**, avec une phrase fixe (le LLM n'est pas rappelé). Une action inconnue de Unity est refusée.

### 5.4 Cas de test partagés

`PixelPilot/docs/PLAYER_CONTEXT_IMPROVEMENT/protocol-fixtures.json` et `sea-wolf-classic/Tools/VoiceValidation/player-context-fixtures.json` décrivent les mêmes cas (négociation, révisions périmées, demandes de langue, accusés répétés). **Toute modification du protocole doit mettre à jour les deux fichiers et les deux implémentations.**

---

## 6. Tests et vérifications

### 6.1 Hôte vocal

Depuis `PixelPilot/bot` :

```powershell
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync python -m unittest discover -s tests -v
uv run --no-sync pyright        # avec les extras local et isolation installés
```

Les mêmes vérifications tournent sur GitHub Actions (`.github/workflows/checks.yml`) pour Python 3.11, 3.12 et 3.13. Les tests unitaires utilisent un faux serveur Ollama (`tests/fixtures/ollama_stub.py`) : ni GPU ni modèle ne sont nécessaires.

Vérifications de bout en bout, **avec le serveur lancé** dans un autre terminal :

| Script | Vérifie |
| --- | --- |
| `verify_runtime.py` | Modèles vocaux en cache et Ollama réellement disponibles |
| `verify_webrtc_language.py` | Une vraie connexion WebRTC en français et en anglais |
| `verify_runtime_language.py` | Le changement de langue en cours de session |
| `verify_player_context.py` | Négociation, contexte du joueur, demandes de langue (résultat dans `.speech-eval/player-context.json`) |
| `verify_noisy_speech.py` | La reconnaissance dans le bruit |

### 6.2 Client Unity

| Vérification | Où |
| --- | --- |
| Configuration et protocole vocal | Menu **SeaWolf > Voice > Run Configuration and Protocol Checks** |
| Contexte du joueur et actions de langue | Menu **SeaWolf > Voice > Validate Player Context and Language Actions** |
| Interopérabilité WebRTC réelle (audio synthétique contre un pair aiortc) | `Tools/VoiceValidation/README.md` (`AiortcFixture.py` + `Run-NativeInterop.ps1`, dans un projet Unity temporaire) |

Ces tests ne couvrent pas le matériel : validez toujours au casque un aller-retour vocal réel, la reconnexion après une coupure, la poignée droite et les transitions de scène.

---

## 7. Construire et livrer

### 7.1 APK pour Meta Quest 3

**Depuis l'éditeur :**

1. **File > Build Profiles** > Android, puis **Switch Platform**.
2. Cocher **Development Build** (obligatoire pour la voix, voir 3.6).
3. Vérifier que toutes les scènes du parcours sont cochées dans la liste (dans cet ordre : `Hub_Arcade`, `PeriscopeView`, `Periscope_Menu`, puis les jeux ; `SampleScene` reste décochée).
4. Choisir le mode de connexion par défaut avec **SeaWolf > Voice > Connection Mode** : pour un casque autonome, **Quest to Laptop (LAN)**. L'adresse pourra de toute façon être changée dans le jeu.
5. **Build** ou **Build And Run** (casque branché).

**En intégration continue :** `Assets/Editor/QuestApkBuild.cs` (méthode `QuestApkBuild.Build`) construit un APK de développement ARM64 / IL2CPP nommé `Builds/Android/SeaWolf-Quest3.apk`, avec le code de version `CI_PIPELINE_IID`. Il passe la configuration vocale en mode LAN avec l'adresse `PIPECAT_LAN_SERVER_ADDRESS`, puis restaure l'asset. Les scripts `ci/*.sh` lancent Unity en conteneur (image GameCI `unityci/editor:6000.6.0f1-android-3`). Variables, licence Unity et signature : voir `Docs/quest-apk-ci.md`.

### 7.2 Exécutable Windows (sans casque)

**File > Build Profiles** > Windows, **Development Build** coché, puis Build. Le dernier build connu produit `Builds/Desktop/Windows/Sea Wolf Classic.exe` (voir `Builds/Desktop/build-log.txt`). Sans casque, `XRPresence`, `DesktopHeadSimulator` et `FlatScreenFallback` adaptent automatiquement le jeu à l'écran.

### 7.3 Hôte vocal

PixelPilot se livre comme code source avec `uv.lock` (installation décrite dans `GUIDE_INSTALLATION_PIXELPILOT.md`). Pour un serveur Linux, chaque push sur `main` publie aussi une image Docker dans le registre GitLab du projet (`.gitlab-ci.yml`).

---

## 8. Recettes

### 8.1 Ajouter un jeu

Côté Unity :

1. Créer la scène du jeu et l'ajouter à la liste des scènes du build.
2. Écrire un gestionnaire qui réalise `IArcadeGameSession` (pause et retour fonctionnent alors automatiquement).
3. Lire les commandes avec `ArcadeInputBindings` (jamais la poignée droite) et les textes avec `Loc`.
4. Pour un classement, utiliser `ArcadeLeaderboard` avec un nouveau fichier JSON et une clé PlayerPrefs de record.
5. Si le jeu s'affiche sur l'écran du périscope, rendre la caméra du jeu dans une RenderTexture ; sinon, cocher `immersive` dans sa fiche.
6. Créer une fiche `GameEntry` dans `Assets/Arcade/Games/` (titre, `gameId` stable, `sceneName`, description, vignette, contrôles, `highScoreKey`) et l'ajouter au `GameCatalog`.

Côté PixelPilot :

7. Ajouter l'identifiant et le titre dans `pixelpilot/game_catalog.py` (`GameId` et `GAME_TITLES`).
8. Ajouter la fiche du jeu dans `config.yaml` (`game_knowledge`), et mettre à jour la consigne système (catalogue, recommandations) et `stt_initial_prompt`.
9. Si le titre est souvent mal transcrit, ajouter ses variantes aux règles de `arcade_tools.py` et de la consigne.
10. Mettre à jour les tests (`tests/test_arcade_tools.py`, `tests/test_config.py`) et les cas de test du protocole.

### 8.2 Ajouter une commande vocale

1. **PixelPilot** : déclarer un `FunctionSchema` dans `arcade_tools.arcade_tools()` (nom, description en français et en anglais, arguments) avec son gestionnaire. Le gestionnaire appelle `ArcadeBridge.send(action, ...)` et ne confirme qu'après le résultat. Ajouter les phrases de confirmation dans `localization.py`.
2. **Unity** : ajouter le `case` de la nouvelle action dans `PipecatVoiceCommands.Execute` et renvoyer un `Result` explicite.
3. Ajouter le cas au filet déterministe de `arcade_tools.py` si la demande peut être exprimée sans que le LLM appelle l'outil.
4. Tester des deux côtés (tests unitaires Python et validations Unity), puis au casque.

### 8.3 Changer de modèle ou de voix

- **LLM** : `ollama pull <modèle>`, puis `ollama.model` dans `config.yaml`. Revalider avec `--check`. Un modèle plus gros améliore les réponses mais augmente la latence et la mémoire vidéo ; ajuster `history.max_characters` à la fenêtre de contexte (voir `ollama ps`).
- **Whisper** : `whisper.model` (par exemple `small`, `medium`, `large-v3-turbo`). Mesurer la latence au casque.
- **Voix** : `language.profiles.<langue>.tts_voice` (voix Kokoro, par exemple `ff_siwis` en français, `af_heart` en anglais).

---

## 9. Dépannage

- **Pare-feu et réseau** : WebRTC utilise TCP 7860 pour la signalisation **et** des ports UDP négociés pour l'audio. Un HTTP qui répond ne prouve pas que l'audio passera. Les réseaux invités isolent souvent les clients.
- **Builds de développement uniquement** pour la voix (HTTP en clair). Une version publique demanderait HTTPS et une authentification.
- **Une seule session vocale** à la fois par processus PixelPilot.
- **Connaissances de l'hôte à synchroniser à la main** : les fiches `game_knowledge` ne sont pas générées depuis Unity. Exemple actuel : la fiche de Sea Wolf Hunt indique une partie de 70 secondes alors que `HuntGameManager.gameDuration` vaut 90 secondes dans la scène.
- **Journalisation des échanges** active par défaut (`logging.log_conversations: true`) : à désactiver en production, car l'exigence 4.6.1 du SRS interdit d'afficher le texte des échanges dans la console.
- **Domaine non rechargé en Play Mode** : réinitialiser explicitement tout état statique (voir 2.3).
- **Contexte du joueur** : l'hôte connaît l'emplacement du joueur et le jeu en cours, mais pas le score ni les ennemis.
- **Ancienne configuration WSL** : `sea-wolf-classic/Docs/WSL-Quest-LAN-Setup.md` et `Tools/VoiceSetup/` décrivent l'ancienne exécution de PixelPilot dans WSL (réseau « mirrored », règles Hyper-V). Avec l'exécution native sous Windows, ces étapes ne sont plus nécessaires : les règles du pare-feu Windows de `GUIDE_INSTALLATION_PIXELPILOT.md` suffisent.

---

## 10. Conventions

- **Git** : branches `feature/...` ou `feat/...` (fonctionnalités), `fix/...` ou `bugfix/...` (corrections), `refactoring/...` (remaniements), fusion dans `main` par merge request GitLab. Messages de commit au format conventionnel quand c'est possible (`feat(context): ...`, `fix(voice): ...`, `docs: ...`).
- **Python** : `ruff` (règles E4, E7, E9, F, I, UP ; lignes de 100 caractères), types vérifiés par `pyright`, tests `unittest` à côté de chaque fonctionnalité.
- **C#** : une classe `MonoBehaviour` par fichier, commentaires `/// <summary>` qui expliquent le rôle et les raisons des choix. Le jeu est commenté en français, le client vocal en grande partie en anglais.
- **Documentation** : toute modification du protocole ou de la configuration se reflète dans `PixelPilot/docs/`, dans ce guide et dans le document d'architecture.
