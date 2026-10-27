# Work Items

## Now

- [ ] Provision `llama3.2:3b` and verify real inference on the deployment machine.
- [ ] Compare compact recognition with standard on real game names and arcade noise.

## Next

- [ ] Build and test the slim container when Docker is available.

## Later

- [ ] Document the WSLg audio prerequisites and recovery steps.

## Completed

- [x] Validate unavailable local audio devices with field-specific startup errors.
- [x] Add strict configuration validation and failure-path regressions.
- [x] Bound inference, speech queues, response length, and conversation history.
- [x] Serialize Whisper decoding off the event loop and drain native playback on shutdown.
- [x] Verify WebRTC readiness/reconnection and synthetic speech with a deterministic LLM fixture.
- [X] Verify WSLg audio playback end to end with `pactl info` and a short test tone.
- [X] Confirm the microphone and speaker device indexes in `bot/config.yaml` on the target machine.
- [X] Run the bot from `bot/` with `uv run bot.py` and confirm a spoken response.
- [x] Enable local audio output in the Pipecat transport.
- [x] Make the local output device index configurable.
- [x] Add a command that prints available input and output audio devices.
