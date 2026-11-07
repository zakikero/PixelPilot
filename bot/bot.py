from pixelpilot import cli as _cli

main = _cli.main
# Pipecat discovers this callback on the executed bot module.
bot = _cli.bot
_quiet_audio_probe = _cli._quiet_audio_probe

if __name__ == "__main__":
    main()
