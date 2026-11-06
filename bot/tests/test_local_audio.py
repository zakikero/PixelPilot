"""Native audio cleanup ordering without using a real microphone or speaker."""

import asyncio
import importlib
import importlib.util
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from pipecat.frames.frames import OutputAudioRawFrame

local_audio = (
    importlib.import_module("pixelpilot.local_audio")
    if importlib.util.find_spec("pyaudio")
    else None
)


@unittest.skipIf(local_audio is None, "Install --extra local for PortAudio tests")
class LocalAudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_write_finishes_before_stream_close(self):
        assert local_audio is not None
        entered, release = threading.Event(), threading.Event()
        events = []

        def write(audio):
            events.append("write started")
            entered.set()
            release.wait(timeout=5)
            events.append("write finished")

        stream = Mock(write=write)
        stream.stop_stream.side_effect = lambda: events.append("stream stopped")
        stream.close.side_effect = lambda: events.append("stream closed")
        output = local_audio.DrainingAudioOutputTransport(
            Mock(), local_audio.LocalAudioTransportParams()
        )
        output._out_stream = stream
        with (
            patch.object(output, "get_event_loop", return_value=asyncio.get_running_loop()),
            patch("pixelpilot.local_audio.BaseOutputTransport.cleanup", new_callable=AsyncMock),
        ):
            writer = asyncio.create_task(
                output.write_audio_frame(OutputAudioRawFrame(b"\0\0", 24000, 1))
            )
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                writer.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await writer
                cleanup = asyncio.create_task(output.cleanup())
                await asyncio.sleep(0.02)
                stream.close.assert_not_called()
                self.assertFalse(cleanup.done())
            finally:
                release.set()
            await asyncio.wait_for(cleanup, timeout=2)
        self.assertEqual(
            events, ["write started", "write finished", "stream stopped", "stream closed"]
        )

    async def test_unavailable_device_has_a_clear_error_and_releases_portaudio(self):
        assert local_audio is not None
        audio = Mock()
        audio.get_device_info_by_index.side_effect = OSError("Invalid device")
        with patch("pipecat.transports.local.audio.pyaudio.PyAudio", return_value=audio):
            with self.assertRaisesRegex(ValueError, "audio.input_device_index"):
                local_audio.ValidatedLocalAudioTransport(
                    local_audio.LocalAudioTransportParams(input_device_index=9999)
                )
        audio.terminate.assert_called_once()
