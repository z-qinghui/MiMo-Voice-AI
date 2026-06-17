"""
Custom STT plugin for MiMo-V2.5-ASR via chat completions endpoint.

The mimo API uses POST /v1/chat/completions with input_audio content type
(not the standard /v1/audio/transcriptions endpoint), requiring a custom plugin.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import wave

import aiohttp
from livekit import rtc
from livekit.agents import (
    APIConnectOptions,
    stt,
    utils,
)
from livekit.agents.types import NOT_GIVEN, NotGivenOr
from livekit.agents.utils import AudioBuffer, is_given

logger = logging.getLogger("mimo-stt")

SAMPLE_RATE = 16000
NUM_CHANNELS = 1


def _pcm_to_wav(pcm_data: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Add WAV header to raw PCM data. Returns complete WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    return buf.getvalue()


class STT(stt.STT):
    """MiMo-V2.5-ASR speech-to-text plugin.

    Converts PCM audio to WAV base64 data URL, sends via chat completions.
    """

    def __init__(
        self,
        *,
        base_url: str = "https://token-plan-cn.xiaomimimo.com/v1",
        api_key: str = "",
        model: str = "mimo-v2.5-asr",
        language: str = "auto",
    ) -> None:
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=False,
                interim_results=False,
            ),
        )
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._language = language

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "mimo"

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        """Send audio to mimo ASR via chat completions, return transcription."""

        # Merge audio frames
        merged = utils.merge_frames(buffer)
        pcm_bytes = merged.data.tobytes()

        # Convert PCM to WAV, then base64 data URL
        wav_bytes = _pcm_to_wav(pcm_bytes)
        b64_audio = base64.b64encode(wav_bytes).decode("ascii")
        data_url = f"data:audio/wav;base64,{b64_audio}"

        # Build request
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": data_url,
                                "format": "wav",
                            },
                        }
                    ],
                }
            ],
            "stream": False,
        }

        lang = language if is_given(language) else self._language
        if lang != "auto":
            payload["asr_options"] = {"language": lang}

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
                timeout=aiohttp.ClientTimeout(total=conn_options.timeout or 30),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.error(f"STT request failed: {resp.status} {text[:300]}")
                    from livekit.agents import APIError
                    raise APIError(f"MiMo STT error: {resp.status} - {text[:200]}")

                result = await resp.json()

        if "error" in result:
            from livekit.agents import APIError
            raise APIError(f"MiMo STT error: {result['error']}")

        choices = result.get("choices", [])
        if not choices or "message" not in choices[0]:
            return stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[stt.SpeechData(language=lang, text="")],
            )

        content = choices[0]["message"].get("content", "")
        usage = result.get("usage", {})
        prompt_details = usage.get("prompt_tokens_details", {})

        logger.info(
            "STT: '%s' (audio_tokens=%s, total=%s, seconds=%s)",
            content,
            prompt_details.get("audio_tokens", 0),
            usage.get("total_tokens", 0),
            usage.get("seconds", 0),
        )

        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[
                stt.SpeechData(
                    language=lang,
                    text=content.strip(),
                    confidence=0.95,
                )
            ],
        )

    def stream(
        self,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions = APIConnectOptions(),
    ) -> RecognizeStream:
        """Create a recognition stream for consecutive calls."""
        return RecognizeStream(
            stt=self,
            conn_options=conn_options,
            base_url=self._base_url,
            api_key=self._api_key,
            model=self._model,
            language=language if is_given(language) else self._language,
        )


class RecognizeStream(stt.RecognizeStream):
    """MiMo STT recognition stream — buffers audio, sends on flush."""

    def __init__(
        self,
        *,
        stt: STT,
        conn_options: APIConnectOptions,
        base_url: str,
        api_key: str,
        model: str,
        language: str,
    ) -> None:
        super().__init__(stt=stt, conn_options=conn_options)
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._language = language
        self._buffer: list[rtc.AudioFrame] = []

    def push_frame(self, frame: rtc.AudioFrame) -> None:
        """Override to accumulate frames before calling parent."""
        self._buffer.append(frame)
        # Debug: log when receiving audio frames
        if len(self._buffer) % 100 == 0:
            logger.info("STT buffer size: %d frames", len(self._buffer))
        # Also pass to parent for sample rate validation
        super().push_frame(frame)

    async def _run(self) -> None:
        """Main loop: read from input_ch, send on flush, push events to event_ch."""

        async def _process_audio(frames: list[rtc.AudioFrame]) -> None:
            """Send buffered audio to ASR and emit result."""
            if not frames:
                return

            # Merge frames and get PCM bytes
            all_pcm = bytearray()
            for f in frames:
                all_pcm.extend(f.data.tobytes() if isinstance(f.data, memoryview) else f.data)
            frames.clear()

            if len(all_pcm) == 0:
                return

            logger.info("STT processing %d bytes of PCM audio", len(all_pcm))
            wav_bytes = _pcm_to_wav(bytes(all_pcm))
            b64_audio = base64.b64encode(wav_bytes).decode("ascii")
            data_url = f"data:audio/wav;base64,{b64_audio}"

            payload = {
                "model": self._model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_audio",
                                "input_audio": {
                                    "data": data_url,
                                    "format": "wav",
                                },
                            }
                        ],
                    }
                ],
                "stream": False,
            }
            if self._language != "auto":
                payload["asr_options"] = {"language": self._language}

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
                        logger.error(f"Stream STT failed: {resp.status}")
                        return
                    result = await resp.json()

            if "error" in result:
                logger.error(f"Stream STT error: {result['error']}")
                return

            choices = result.get("choices", [])
            content = ""
            if choices and "message" in choices[0]:
                content = choices[0]["message"].get("content", "")

            event = stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[
                    stt.SpeechData(
                        language=self._language,
                        text=content.strip(),
                        confidence=0.95,
                    )
                ],
            )
            self._event_ch.send_nowait(event)

        logger.info("STT RecognizeStream _run started, waiting for audio...")

        # Read from input channel
        while True:
            try:
                data = await self._input_ch.__anext__()
            except StopAsyncIteration:
                break

            if isinstance(data, stt.RecognizeStream._FlushSentinel):
                logger.info("STT FlushSentinel received, processing %d frames", len(self._buffer))
                await _process_audio(list(self._buffer))
            else:
                # data is already added in push_frame, just accumulate
                pass

        # Process any remaining audio on close
        logger.info("STT stream closing, processing remaining %d frames", len(self._buffer))
        await _process_audio(list(self._buffer))
