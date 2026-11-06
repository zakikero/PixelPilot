"""Local PortAudio validation and safe ordering of playback teardown.

These narrow overrides target Pipecat 1.12.0; no alternate PortAudio build is used.
"""

import asyncio

from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.local.audio import (
    LocalAudioOutputTransport,
    LocalAudioTransport,
    LocalAudioTransportParams,
)


class DrainingAudioOutputTransport(LocalAudioOutputTransport):
    def __init__(self, py_audio, params):
        super().__init__(py_audio, params)
        self._closing = False

    async def write_audio_frame(self, frame):
        if self._closing:
            return False
        return await super().write_audio_frame(frame)

    async def cleanup(self):
        self._closing = True
        try:
            await BaseOutputTransport.cleanup(self)
        finally:
            # A cancelled run_in_executor future does not stop stream.write().
            # Join actual native work before closing the stream it is using.
            await asyncio.to_thread(self._executor.shutdown, wait=True, cancel_futures=True)
            if self._out_stream is not None:
                stream, self._out_stream = self._out_stream, None
                try:
                    await asyncio.to_thread(stream.stop_stream)
                finally:
                    await asyncio.to_thread(stream.close)


class ValidatedLocalAudioTransport(LocalAudioTransport):
    def __init__(self, params: LocalAudioTransportParams):
        super().__init__(params)
        self._closed = False
        try:
            for direction, index in (
                ("input", params.input_device_index),
                ("output", params.output_device_index),
            ):
                try:
                    info = (
                        self._pyaudio.get_device_info_by_index(index)
                        if index is not None
                        else getattr(self._pyaudio, f"get_default_{direction}_device_info")()
                    )
                    if int(info[f"max{direction.capitalize()}Channels"]) < 1:
                        raise ValueError("device has no channels in the selected direction")
                except (OSError, ValueError, IndexError) as error:
                    raise ValueError(
                        f"audio.{direction}_device_index ({index}) is unavailable; "
                        "run: uv run --extra local audio_devices.py"
                    ) from error
        except BaseException:
            self.close()
            raise

    def output(self):
        if self._output is None:
            self._output = DrainingAudioOutputTransport(self._pyaudio, self._params)
        return self._output

    def close(self):
        """Release the shared PortAudio instance after pipeline cleanup."""
        if not self._closed:
            self._closed = True
            self._pyaudio.terminate()
