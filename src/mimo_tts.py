"""
Custom TTS plugin for MiMo-V2.5-TTS via chat completions endpoint.

The mimo API uses POST /v1/chat/completions with assistant role message
(not the standard /v1/audio/speech endpoint), requiring a custom plugin.
"""

from __future__ import annotations

import base64
import io
import logging
import wave

import aiohttp
from livekit import rtc
from livekit.agents import (
    APIConnectOptions,
    tts,
    utils,
)
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

logger = logging.getLogger("mimo-tts")

SAMPLE_RATE = 24000
NUM_CHANNELS = 1


def _wav_to_pcm(wav_bytes: bytes) -> tuple[bytes, int, int]:
    """Extract raw PCM data from WAV bytes. Returns (pcm_data, sample_rate, num_channels)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sample_rate = wf.getframerate()
        num_channels = wf.getnchannels()
        pcm = wf.readframes(wf.getnframes())
    return pcm, sample_rate, num_channels


def _pcm_bytes_to_mono_16bit(pcm: bytes, src_channels: int, sample_width: int) -> bytes:
    """Convert multi-channel PCM to mono 16-bit."""
    import struct
    if src_channels == 1 and sample_width == 2:
        return pcm

    result = bytearray()
    if sample_width == 2:
        fmt = f"<{src_channels}h"
        frame_size = src_channels * 2
        for i in range(0, len(pcm), frame_size):
            samples = struct.unpack(fmt, pcm[i:i + frame_size])
            mono = sum(samples) // src_channels
            result.extend(struct.pack("<h", max(-32768, min(32767, mono))))
    return bytes(result)


class TTS(tts.TTS):
    """MiMo-V2.5-TTS text-to-speech plugin.

    Sends text via chat completions with assistant role,
    receives base64 WAV audio, decodes and streams as audio frames.
    """

    def __init__(
        self,
        *,
        base_url: str = "https://token-plan-cn.xiaomimimo.com/v1",
        api_key: str = "",
        model: str = "mimo-v2.5-tts",
        voice: str = "Chloe",
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=SAMPLE_RATE,
            num_channels=NUM_CHANNELS,
        )
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._voice = voice

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "mimo"

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> "ChunkedStream":
        """Synthesize speech from text. Returns a stream of SynthesizedAudio chunks."""
        return ChunkedStream(
            tts=self,
            input_text=text,
            conn_options=conn_options,
            base_url=self._base_url,
            api_key=self._api_key,
            model=self._model,
            voice=self._voice,
        )

    def stream(
        self,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> "SynthesizeStream":
        """Create a streaming TTS stream."""
        return SynthesizeStream(
            tts=self,
            conn_options=conn_options,
            base_url=self._base_url,
            api_key=self._api_key,
            model=self._model,
            voice=self._voice,
        )


class ChunkedStream(tts.ChunkedStream):
    """Non-streaming chunked TTS — fetches complete audio, outputs as frames."""

    def __init__(
        self,
        *,
        tts: TTS,
        input_text: str,
        conn_options: APIConnectOptions,
        base_url: str,
        api_key: str,
        model: str,
        voice: str,
    ) -> None:
        super().__init__(tts=tts, input_text=input_text, conn_options=conn_options)
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._voice = voice

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        """Fetch TTS audio from mimo API and push to output emitter."""

        # Initialize output as raw PCM
        output_emitter.initialize(
            request_id=utils.shortuuid(),
            sample_rate=SAMPLE_RATE,
            num_channels=NUM_CHANNELS,
            mime_type="audio/pcm",
            stream=False,
        )

        # Request TTS from mimo API
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "assistant",
                    "content": self._input_text,
                }
            ],
            "audio": {
                "voice": self._voice,
            },
        }

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self._base_url}/chat/completions"

        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=self._conn_options.timeout or 30),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    from livekit.agents import APIError
                    raise APIError(f"MiMo TTS error: {resp.status} - {body[:200]}")

                result = await resp.json()

        if "error" in result:
            from livekit.agents import APIError
            raise APIError(f"MiMo TTS error: {result['error']}")

        choices = result.get("choices", [])
        if not choices:
            from livekit.agents import APIError
            raise APIError("MiMo TTS: no choices in response")

        message = choices[0].get("message", {})
        audio = message.get("audio", {})

        if not isinstance(audio, dict) or "data" not in audio:
            from livekit.agents import APIError
            raise APIError(
                f"MiMo TTS: no audio data. Message keys: {list(message.keys())}"
            )

        wav_bytes = base64.b64decode(audio["data"])
        logger.info(
            "TTS: synthesized %d bytes, text='%.50s...', voice=%s, id=%s",
            len(wav_bytes),
            self._input_text,
            self._voice,
            audio.get("id", "N/A"),
        )

        # Extract PCM from WAV and push
        pcm, wav_sr, wav_channels = _wav_to_pcm(wav_bytes)
        pcm = _pcm_bytes_to_mono_16bit(pcm, wav_channels, 2)

        # Push PCM bytes — AudioEmitter handles frame assembly and sample rate conversion
        output_emitter.push(pcm)
        output_emitter.flush()


class SynthesizeStream(tts.SynthesizeStream):
    """Streaming TTS — for use with StreamAdapter to convert streaming to chunked."""

    def __init__(
        self,
        *,
        tts: TTS,
        conn_options: APIConnectOptions,
        base_url: str,
        api_key: str,
        model: str,
        voice: str,
    ) -> None:
        super().__init__(tts=tts, conn_options=conn_options)
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._voice = voice
        self._accumulated_text = ""

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        """Read text tokens, synthesize when flushed."""

        self._accumulated_text = ""

        while True:
            try:
                data = await self._input_ch.__anext__()
            except StopAsyncIteration:
                break

            if isinstance(data, tts.SynthesizeStream._FlushSentinel):
                if self._accumulated_text.strip():
                    await self._synthesize_chunk(output_emitter, self._accumulated_text)
                    self._accumulated_text = ""
            else:
                self._accumulated_text += data

    async def _synthesize_chunk(self, output_emitter: tts.AudioEmitter, text: str) -> None:
        """Synthesize a text chunk and push audio."""
        payload = {
            "model": self._model,
            "messages": [{"role": "assistant", "content": text}],
            "audio": {
                "voice": self._voice,
            },
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self._base_url}/chat/completions"

        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status != 200:
                    return
                result = await resp.json()

        audio = result.get("choices", [{}])[0].get("message", {}).get("audio", {})
        if "data" not in audio:
            return

        wav_bytes = base64.b64decode(audio["data"])
        pcm, wav_sr, wav_channels = _wav_to_pcm(wav_bytes)
        pcm = _pcm_bytes_to_mono_16bit(pcm, wav_channels, 2)
        output_emitter.push(pcm)
        output_emitter.flush()
