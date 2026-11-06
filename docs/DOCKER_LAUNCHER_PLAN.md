# Docker launcher plan

## Goal

Create one executable host-side command that prepares and launches PixelPilot.
The command should:

- Check required host tools and Docker availability.
- Detect whether the configuration requests CUDA.
- Verify NVIDIA drivers and Docker GPU support when CUDA is enabled.
- Verify that Ollama is running.
- Read the configured Ollama model from `bot/config.yaml`.
- Pull the model only when it is missing.
- Start the PixelPilot container with the shared configuration mounted read-only.
- Preserve the model cache between container launches.
- Create a `tmux` session with live PixelPilot logs and status views.
- Provide start, stop, restart, status, logs, and check operations.

## Recommended implementation

Use a Bash script first. This deployment is Linux-oriented and already depends
on Docker, Ollama, NVIDIA tools, `curl`, and `tmux`. Bash can invoke these
commands directly without adding a runtime or packaging step.

Suggested location:

```text
scripts/pixelpilot
```

Make it executable:

```bash
chmod +x scripts/pixelpilot
```

Use Python only if the launcher later needs substantial YAML manipulation,
cross-platform behavior, structured output, or complex state management. A
Python launcher would be more maintainable for those cases, but Bash is the
smallest and most direct solution for the current Linux/tmux workflow.

## Suggested commands

```bash
./scripts/pixelpilot check
./scripts/pixelpilot start
./scripts/pixelpilot logs
./scripts/pixelpilot status
./scripts/pixelpilot restart
./scripts/pixelpilot stop
```

The default action may be `start`, so the launcher can be run as:

```bash
./scripts/pixelpilot
```

## Preflight checks

The `check` and `start` operations should verify:

1. `docker` is installed and the Docker daemon is reachable.
2. `ollama` is installed if the launcher manages a host Ollama service.
3. `curl` is installed for HTTP readiness checks.
4. `tmux` is installed when live terminal multiplexing is requested.
5. `bot/config.yaml` exists and is readable.
6. The configured Ollama model is non-empty.
7. If `whisper.device` is `cuda` or `auto`:
   - `nvidia-smi` succeeds.
   - Docker can run a GPU-enabled test container.
   - The PixelPilot container is launched with `--gpus all`.

If CUDA is requested but the GPU checks fail, stop with an actionable error
instead of silently falling back to CPU. CPU operation should be explicit by
setting the configuration to:

```yaml
whisper:
  device: cpu
  compute_type: int8
```

## Ollama preparation

The launcher should:

1. Check `http://localhost:11434/api/tags`.
2. Start Ollama only if it is not already responding and the host setup
   supports starting it.
3. Read the model name from `bot/config.yaml`.
4. Query `ollama list`.
5. Run `ollama pull MODEL` only when that model is absent.
6. Wait for the model service to respond before starting PixelPilot.

Do not pull the model on every launch. The check must be idempotent.

The container should continue to connect to the host Ollama service through:

```text
http://host.docker.internal:11434/v1
```

with Docker's host mapping:

```text
--add-host=host.docker.internal:host-gateway
```

## Container launch

The launcher should use a stable container name and a persistent cache:

```bash
docker run -d \
  --name pixelpilot \
  --restart unless-stopped \
  --gpus all \
  -p 7860:7860 \
  --add-host=host.docker.internal:host-gateway \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434/v1 \
  -v "$PROJECT_ROOT/bot/config.yaml:/config/config.yaml:ro" \
  -v pixelpilot-cache:/home/appuser/.cache \
  pixelpilot:latest
```

Only add `--gpus all` when the selected configuration requires or supports
GPU execution and the host GPU check passed.

The configuration is mounted from the host, so changing `bot/config.yaml`
requires restarting the container but does not require rebuilding the image.

## `tmux` layout

Use one named session, for example `pixelpilot`, with:

- A PixelPilot log window:
  `docker logs -f --tail 100 -t pixelpilot`
- A health window:
  `watch -n 2 'docker inspect --format="{{.State.Status}} {{.State.Health.Status}}" pixelpilot'`
- An optional Ollama window if the launcher starts `ollama serve` itself.

If the session already exists, attach to it rather than creating duplicate
windows. `logs` should attach to the log window or run `docker logs -f`
directly when tmux is unavailable.

## Lifecycle behavior

### `start`

- Run preflight checks.
- Prepare Ollama and its model.
- Stop or replace a stale PixelPilot container only when it belongs to this
  launcher.
- Start PixelPilot detached.
- Wait for the container health status to become `healthy`.
- Create or reuse the tmux monitoring session.

### `stop`

- Stop the PixelPilot container.
- Leave Ollama running unless an explicit `--stop-ollama` option is added.
- Keep the named model-cache volume.

### `restart`

- Stop PixelPilot.
- Start it again using the current host configuration.
- Do not rebuild or pull the image unless explicitly requested.

### `status`

Display:

- Container state and health.
- Port `7860` availability.
- Ollama availability.
- Configured model presence.
- GPU availability when CUDA is configured.
- The tmux session state.

### `check`

Run all validations without changing containers, pulling models, or opening
tmux. A separate `prepare` command may be added later if model pulling should
be explicit.

## Docker responsibilities

Docker should provide:

- The PixelPilot image and Python dependencies.
- Runtime Linux libraries.
- The non-root application user.
- Port mapping.
- Configuration and cache mounts.
- GPU pass-through when requested.
- Restart policy.
- Health checks.
- Container log capture.

The host launcher should provide:

- NVIDIA driver and Docker GPU checks.
- Ollama startup and model pulling.
- Reading host configuration.
- `tmux` session management.
- User-friendly validation and lifecycle commands.

Do not install host drivers, start host services, or create tmux sessions from
the Dockerfile.

## Future improvements

- Add a `docker-compose.yml` for declarative container settings.
- Use a pinned image digest for production.
- Add image pull/build commands to the launcher.
- Add log rotation configuration.
- Add a configurable project root and image tag.
- Add a systemd user service for machines that should start PixelPilot at login.
- Add integration tests using mocked `docker`, `ollama`, `curl`, and `tmux`
  commands.
