"""List audio devices available to the local bot environment."""


def main() -> None:
    """Print input and output devices with their PortAudio indexes."""
    try:
        import pyaudio
    except ImportError as error:
        raise SystemExit("Install local audio first: uv sync --extra local") from error

    audio = pyaudio.PyAudio()
    try:
        devices = [audio.get_device_info_by_index(i) for i in range(audio.get_device_count())]
        for direction in ("Input", "Output"):
            print(f"{direction} devices:")
            for index, device in enumerate(devices):
                if int(device[f"max{direction}Channels"]) > 0:
                    print(f"  {index}: {device['name']}")
    finally:
        audio.terminate()


if __name__ == "__main__":
    main()
