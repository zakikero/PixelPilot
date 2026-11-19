# Docker deployment

The image runs the SeaWolf SmallWebRTC agent as UID 10001, using the locked
Python dependencies. It includes the shared SeaWolf defaults at `/app/config.yaml`;
mount your own YAML at that path to change models, prompt, voice and bot
behavior without rebuilding. Local host audio and optional RNNoise/VoxLock
extras are not installed in this WebRTC image.

## Build and run

To test the code in this checkout, build the image locally. Run from the
repository root:

```bash
docker build --pull -t pixelpilot:local ./bot
cp bot/config.yaml bot/config.runtime.yaml
```

Edit `bot/config.runtime.yaml`. The shipped SeaWolf profile uses CUDA; either
provide an NVIDIA GPU or change Whisper to `device: cpu` and
`compute_type: int8`. The compact profile below overrides Whisper to the
smaller multilingual base model on CPU.

Ollama runs separately and must have the configured model installed
(`ollama pull llama3.2:3b` for the default). On native Linux, host networking
allows the bot to reach host Ollama at `127.0.0.1:11434`.

```bash
docker run -d --name pixelpilot --init --restart unless-stopped \
  --network host \
  --mount type=bind,src="$(pwd)/bot/config.runtime.yaml",dst=/app/config.yaml,readonly \
  --mount type=volume,src=pixelpilot-model-cache,dst=/home/appuser/.cache \
  -e PIXELPILOT_PROFILE=compact \
  pixelpilot:local
```

For the configured CUDA model, replace `-e PIXELPILOT_PROFILE=compact` with
`--gpus all`. The host needs a compatible NVIDIA driver and NVIDIA Container
Toolkit. CUDA user-space libraries are installed through the locked Python
dependencies. Model weights download on first use into the persistent cache.

After editing the host YAML, recreate the container using the same run command
(`docker rm -f pixelpilot` first), or use Compose as below. This also handles
editors that replace the file atomically. No image rebuild is needed. Active
conversations keep their existing settings; new sessions reload the file.

The image entrypoint explicitly selects `/app/config.yaml`; `PIXELPILOT_CONFIG`
does not override it. To mount a different path, append
`--config /your/mounted/config.yaml` to the run command. Append runner options
such as `--ice-servers` or `--allowed-origins` after the image name.
Keep the internal HTTP port at 7860 for the built-in health check.

## Compose

The root `compose.yaml` mounts `bot/config.yaml` by default and uses
host networking. To build locally with your edited runtime file and CPU mode:

```bash
PIXELPILOT_IMAGE=pixelpilot:local \
PIXELPILOT_CONFIG_FILE=./bot/config.runtime.yaml \
PIXELPILOT_PROFILE=compact docker compose up -d --build
```

For GPU inference with the configured model:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml up -d
```

Set `PIXELPILOT_CONFIG_FILE` to use another host YAML. Set `OLLAMA_BASE_URL`
to reach a different Ollama host, and `PIPECAT_ICE_SERVERS` for STUN/TURN.
When set, `OLLAMA_BASE_URL` overrides the YAML host. Ensure the mounted file
is readable by UID 10001; it can remain read-only inside the container.
The bind mount requires an existing file, so a typo fails instead of creating
a directory.

After config edits, repeat the same environment values and Compose files with
`docker compose up -d --force-recreate`. For an image update, use
`docker compose pull && docker compose up -d`. These reuse the model cache.

## Ports and WebRTC

All HTTP routes share **TCP 7860**, bound to `0.0.0.0`:

| Route | Purpose |
| --- | --- |
| `GET /client/` | Browser client |
| `GET /status` | Runner liveness and supported transports |
| `POST /start` | Create a WebRTC session and return connection details |
| `POST /api/offer` | SDP offer/answer signaling |
| `PATCH /api/offer` | Additional ICE candidates |
| `/sessions/{session_id}/...` | Session-scoped proxy used by the start flow |

Unity connects to `http://<docker-host>:7860/api/offer`. On the same machine,
open `http://localhost:7860/client/`. Remote browser microphone access needs
a secure context, typically HTTPS through a reverse proxy; localhost is
permitted for development. Forward the signaling routes, including PATCH and
session paths, through that proxy.

WebRTC audio and data channels use ICE-selected **UDP media ports**, separate
from HTTP. The pinned aiortc transport does not configure a fixed media port
range. Publishing only `-p 7860:7860` exposes signaling but does not guarantee
audio connectivity. Native Linux host networking avoids container NAT and
allows the host's negotiated ports to be used directly; host firewalls and
network routing must still allow the resulting peer traffic. Do not add an
arbitrary UDP EXPOSE range and assume aiortc will use it.

Docker Desktop 4.34+ requires its **Enable host networking** setting for this
Compose setup. WSL integration and Windows firewall/routing also need to make
the selected ICE candidates reachable from the Quest/client. A working
`/status` response alone does not verify WebRTC media connectivity.
See [Docker host networking](https://docs.docker.com/engine/network/drivers/host/).

Across NAT or restrictive networks, configure a reachable STUN/TURN service on
the bot and client. Pipecat accepts a JSON array through an environment file:

```dotenv
PIPECAT_ICE_SERVERS=[{"urls":"stun:stun.example.com:3478"},{"urls":"turn:turn.example.com:3478","username":"USER","credential":"SECRET"}]
```

Pass that file with `docker run --env-file /path/to/runtime.env ...`, or set
the environment variable before running Compose. With `POST /start`, the
runner returns its ICE configuration; direct-offer clients must configure
matching ICE servers themselves. TURN listening and relay ports belong to
the separate TURN server and must be reachable there. STUN alone cannot
guarantee connectivity through every NAT. For bridge networking, publish TCP
7860, configure TURN, and use an Ollama address reachable from the container
(`host.docker.internal` on Docker Desktop, or a host-gateway mapping on Linux).
Validate an actual audio session on the target network.
See [Pipecat's development runner](https://docs.pipecat.ai/server/utilities/runner/guide).

## GitLab image publishing

The root `.gitlab-ci.yml` runs on pushes to `main`. Use a local build when
testing a merge-request branch before merge. The pipeline uses GitLab's
built-in registry credentials and rootless BuildKit to build `bot/Dockerfile`
for **linux/amd64** and push:

- `$CI_REGISTRY_IMAGE:latest`: the current main build.
- `$CI_REGISTRY_IMAGE:build-<pipeline IID>-<short commit SHA>`: a distinct version
  for each push, suitable for pinning or rolling back.
- `$CI_REGISTRY_IMAGE:buildcache`: intermediate layers used to speed up builds.

The Docker build validates the bundled config and imports the voice pipeline
as the runtime user, catching missing runtime libraries without downloading
models. Builds are serialized, automatic cancellation is disabled, and older
queued/retried commits publish their version without overwriting `latest`
when main has advanced. A failed build does not replace the working latest.
A pipeline retry reuses that pipeline's version tag.

GitLab Container Registry and a Linux amd64 runner must be enabled. GitLab.com
hosted runners support this rootless BuildKit setup; a self-managed runner
must permit its user namespaces/mount operations. No personal token is needed
for CI. See [GitLab's BuildKit setup](https://docs.gitlab.com/ci/docker/using_buildkit/).

To pull the latest published image and update a Compose deployment:

```bash
IMAGE=registry.gitlab.com/polytechnique-montr-al/log89xx/26-3/equipe-9/pixelpilot
# For this private project, use a deploy token with read_registry when prompted.
docker login registry.gitlab.com
docker pull registry.gitlab.com/polytechnique-montr-al/log89xx/26-3/equipe-9/pixelpilot:latest
docker compose pull
docker compose up -d
```

To extract the bundled defaults without a repository checkout:

```bash
docker run --rm --entrypoint cat "$IMAGE:latest" /app/config.yaml > config.yaml
```

Mount that file at `/app/config.yaml` in your run command after editing it.

Set `PIXELPILOT_IMAGE="$IMAGE:build-123-abcdef12"` when you want a specific
published version. Keep config/secrets in runtime mounts/environment files;
the build-context allowlist excludes `.env`, local configs, model caches,
installers and virtual environments.

## Verification

```bash
docker inspect --format '{{.State.Health.Status}}' pixelpilot
curl --fail http://localhost:7860/status
docker logs pixelpilot
```

The health check proves HTTP liveness, not Ollama readiness, model loading,
GPU inference or successful peer audio. To check the mounted configuration
and Ollama without loading models, run `docker exec pixelpilot python bot.py
--config /app/config.yaml --check`. Finally connect a browser/Unity client
and confirm speech recognition and a spoken reply on the deployment network.
