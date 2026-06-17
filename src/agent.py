"""
LiveKit Voice AI Agent with MiMo-V2.5 models.

Direct room connection (no worker dispatch needed for local demo).

Usage:
    python -m src.agent
"""

import os
import json
import sys
import asyncio
import contextlib
import logging
from pathlib import Path
from datetime import datetime

from dotenv import load_dotenv
from livekit import rtc, api
from livekit.agents import (
    AgentSession,
    Agent,
    AutoSubscribe,
    room_io,
)
from livekit.plugins import openai

from .mimo_stt import STT as MimoSTT
from .mimo_tts import TTS as MimoTTS

# Silero VAD
try:
    from livekit.plugins import silero
    _HAS_SILERO = True
except ImportError:
    silero = None
    _HAS_SILERO = False

# Load .env
_project_root = Path(__file__).resolve().parent.parent
load_dotenv(_project_root / ".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mimo-agent")

# ---- Config ----
MIMO_BASE_URL = os.getenv("MIMO_BASE_URL", "https://token-plan-cn.xiaomimimo.com/v1")
MIMO_API_KEY = os.getenv("MIMOAPIKEY", "")

LIVEKIT_URL = os.getenv("LIVEKIT_URL", "ws://localhost:7880")
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "devkey")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "secretsecretsecretsecret1234")

ROOM_NAME = os.getenv("ROOM_NAME", "demo-room")
AGENT_IDENTITY = os.getenv("AGENT_IDENTITY", "mimo-agent-" + datetime.now().strftime("%H%M%S"))

# Voice config — can be changed at runtime via /api/voice endpoint
VOICE_CONFIG_FILE = os.getenv("VOICE_CONFIG_FILE", "/tmp/mimo_voice.txt")

# VAD config — can be changed at runtime via /api/vad endpoint
VAD_CONFIG_FILE = os.getenv("VAD_CONFIG_FILE", "/tmp/mimo_vad.json")

# LLM config — can be changed at runtime via /api/llm endpoint
LLM_CONFIG_FILE = os.getenv("LLM_CONFIG_FILE", "/tmp/mimo_llm.json")


def get_current_voice() -> str:
    """Read the current voice from config file, env var, or default."""
    # Env var takes priority
    env_voice = os.getenv("MIMO_TTS_VOICE", "")
    if env_voice:
        return env_voice
    # Try config file (written by token server when user changes voice)
    try:
        if os.path.exists(VOICE_CONFIG_FILE):
            with open(VOICE_CONFIG_FILE) as f:
                voice = f.read().strip()
                if voice:
                    return voice
    except Exception:
        pass
    return "冰糖"  # Default Chinese female voice


def get_vad_config() -> dict:
    """Read VAD config from JSON file, with defaults."""
    defaults = {
        "min_silence_duration": 0.25,
        "min_speech_duration": 0.3,
    }
    try:
        if os.path.exists(VAD_CONFIG_FILE):
            with open(VAD_CONFIG_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    # Validate and merge with defaults
                    for key in defaults:
                        if key in data and isinstance(data[key], (int, float)):
                            defaults[key] = float(data[key])
    except Exception:
        pass
    return defaults


def get_llm_config() -> dict:
    """Read LLM config from JSON file, with defaults."""
    defaults = {
        "thinking_enabled": False,  # Disable thinking for faster voice response
    }
    try:
        if os.path.exists(LLM_CONFIG_FILE):
            with open(LLM_CONFIG_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for key in defaults:
                        if key in data:
                            defaults[key] = bool(data[key])
    except Exception:
        pass
    return defaults


async def _data_publisher(room, queue):
    """Background task: publish data messages from queue as soon as they arrive."""
    while True:
        msg_type, text = await queue.get()
        try:
            await room.local_participant.publish_data(
                json.dumps({"type": msg_type, "text": text}).encode(),
                reliable=True,
            )
        except Exception as e:
            logger.warning("Failed to publish %s: %s", msg_type, e)
        queue.task_done()


def create_session() -> AgentSession:
    """Create a configured AgentSession with MiMo models."""

    logger.info("Creating AgentSession with MiMo models...")
    logger.info("  MIMO Base URL: %s", MIMO_BASE_URL)
    llm_config = get_llm_config()
    logger.info("  LLM: mimo-v2.5-pro (thinking=%s)", "enabled" if llm_config["thinking_enabled"] else "disabled")
    logger.info("  STT: mimo-v2.5-asr")
    logger.info("  TTS: mimo-v2.5-tts")

    if _HAS_SILERO:
        vad_config = get_vad_config()
        min_silence = vad_config["min_silence_duration"]
        min_speech = vad_config["min_speech_duration"]
        logger.info("  VAD: silero (min_silence=%.2fs, min_speech=%.2fs, activation=0.3)",
                    min_silence, min_speech)
        vad = silero.VAD.load(
            min_silence_duration=min_silence,
            min_speech_duration=min_speech,
            activation_threshold=0.3,
        )
    else:
        logger.warning("  VAD: silero not installed, using default")
        vad = None

    return AgentSession(
        vad=vad,
        stt=MimoSTT(
            base_url=MIMO_BASE_URL,
            api_key=MIMO_API_KEY,
            model="mimo-v2.5-asr",
            language="zh",
        ),
        llm=openai.LLM(
            model="mimo-v2.5-pro",
            base_url=MIMO_BASE_URL,
            api_key=MIMO_API_KEY,
            temperature=0.7,
            extra_body={"thinking": {"type": "disabled" if not get_llm_config()["thinking_enabled"] else "enabled"}},
        ),
        tts=MimoTTS(
            base_url=MIMO_BASE_URL,
            api_key=MIMO_API_KEY,
            model="mimo-v2.5-tts",
            voice=get_current_voice(),
        ),
    )


async def _cleanup_stale_agents():
    """Remove stale agent participants from the LiveKit room before connecting.

    When an agent process is killed, its LiveKit room session persists until
    the server's participant timeout (typically 15-30s). This stale participant
    confuses AgentSession track management, causing it to unsubscribe from
    legitimate user audio tracks.

    This function uses the LiveKit Server API to forcibly remove any
    mimo-agent-* participants (except the current agent) from the room.
    """
    http_url = LIVEKIT_URL.replace("ws://", "http://")

    # Admin token with room_admin grant
    admin_token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity("admin-cleaner") \
        .with_grants(api.VideoGrants(
            room_admin=True,
            room=ROOM_NAME,
        )).to_jwt()

    headers = {
        "Authorization": f"Bearer {admin_token}",
        "Content-Type": "application/json",
    }

    try:
        import aiohttp
        async with aiohttp.ClientSession() as session:
            # List participants in the room
            list_url = f"{http_url}/twirp/livekit.RoomService/ListParticipants"
            async with session.post(list_url, headers=headers,
                                    json={"room": ROOM_NAME},
                                    timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    logger.warning("Failed to list room participants: %s", resp.status)
                    return
                data = await resp.json()

            participants = data.get("participants", [])
            for p in participants:
                identity = p.get("identity", "")
                # Remove stale mimo-agent-* participants from previous sessions
                if identity.startswith("mimo-agent-") and identity != AGENT_IDENTITY:
                    logger.info(
                        "Removing stale agent participant: %s (sid=%s)",
                        identity, p.get("sid", "?"),
                    )
                    remove_url = (
                        f"{http_url}/twirp/livekit.RoomService/RemoveParticipant"
                    )
                    async with session.post(
                        remove_url, headers=headers,
                        json={"room": ROOM_NAME, "identity": identity},
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as rm_resp:
                        if rm_resp.status == 200:
                            logger.info("Successfully removed %s", identity)
                        else:
                            logger.warning(
                                "Failed to remove %s: %s", identity, rm_resp.status
                            )
    except Exception as e:
        logger.warning("Failed to clean up stale agents: %s", e)


async def main():
    """Connect agent directly to a room and start listening."""

    if not MIMO_API_KEY:
        logger.error("MIMOAPIKEY not set. Add to .env or set as environment variable.")
        return

    # 0. Clean up stale agent participants from previous sessions
    await _cleanup_stale_agents()

    # 1. Generate access token for the agent
    token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity(AGENT_IDENTITY) \
        .with_name("MiMo AI Assistant") \
        .with_grants(api.VideoGrants(
            room_join=True,
            room=ROOM_NAME,
            can_publish=True,
            can_subscribe=True,
        )).to_jwt()

    logger.info("Agent identity: %s, room: %s", AGENT_IDENTITY, ROOM_NAME)

    # 2. Create and connect room
    room = rtc.Room()
    try:
        await room.connect(LIVEKIT_URL, token)
        logger.info("Connected to room: %s", ROOM_NAME)
        # Log existing participants and tracks
        for p in room.remote_participants.values():
            logger.info("  Remote participant: %s (sid=%s)", p.identity, p.sid)
            for t in p.track_publications.values():
                logger.info("    Track: %s kind=%s source=%s muted=%s", t.sid, t.kind, t.source, t.muted)
    except Exception as e:
        logger.error("Failed to connect to room: %s", e)
        return

    # Track current user for auto-restart on identity change.
    # SDK's ParticipantAudioInputStream rejects tracks from new identities
    # after the first participant is set. Workaround: restart agent process.
    _current_user_identity = [None]  # list so nested functions can mutate
    _restart_needed = [False]

    def _is_agent(identity: str) -> bool:
        return identity.startswith("mimo-agent-") or identity.startswith("admin")

    # Register track subscription handler for debugging
    @room.on("track_subscribed")
    def on_track_subscribed(track, publication, participant):
        logger.info("Subscribed to track: %s kind=%s source=%s from %s",
                     track.sid, track.kind,
                     getattr(publication, 'source', '?'),
                     getattr(participant, 'identity', '?'))

    @room.on("track_unsubscribed")
    def on_track_unsubscribed(track, publication, participant):
        logger.info("Unsubscribed from track: %s kind=%s from %s",
                     track.sid, track.kind,
                     getattr(participant, 'identity', '?'))

    @room.on("participant_connected")
    def on_participant_connected(participant):
        if _is_agent(participant.identity):
            return
        if _current_user_identity[0] is None:
            _current_user_identity[0] = participant.identity
            logger.info("Active user: %s", participant.identity)
        elif _current_user_identity[0] != participant.identity:
            logger.info(
                "User changed: %s -> %s, scheduling agent restart",
                _current_user_identity[0], participant.identity,
            )
            _restart_needed[0] = True

    # Check for existing non-agent participants (handler won't fire for them)
    for p in room.remote_participants.values():
        if not _is_agent(p.identity):
            if _current_user_identity[0] is None:
                _current_user_identity[0] = p.identity
                logger.info("Active user: %s", p.identity)

    # 3. Create data message queue + publisher (ensures real-time delivery)
    data_queue = asyncio.Queue()
    publisher_task = asyncio.create_task(_data_publisher(room, data_queue),
                                         name="data_publisher")

    # 4. Create agent and session
    agent = Agent(
        instructions=(
            "你是一个友好的中文语音助手，名字叫MiMo。"
            "请用简洁、自然的中文回答问题。"
            "回答时保持语音友好、亲切的语气。"
            "每次回答尽量控制在2-3句话以内，方便语音交互。"
        ),
    )

    session = create_session()

    # 5. Set up event listeners for real-time chat display
    def on_user_transcribed(ev):
        """Publish user's speech text to the room for chat display — immediately via queue."""
        text = getattr(ev, "transcript", "")
        if text and getattr(ev, "is_final", False):
            logger.info("User said: %s", text)
            try:
                data_queue.put_nowait(("user_speech", text))
            except asyncio.QueueFull:
                logger.warning("Data queue full, dropping user_speech")

    def on_conversation_item(ev):
        """Publish agent's response text to the room for chat display — immediately via queue."""
        item = getattr(ev, "item", None)
        if item and hasattr(item, "role") and item.role == "assistant" and item.content:
            raw = item.content
            # item.content may be a list of strings or a list of ContentPart dicts
            if isinstance(raw, list):
                parts = []
                for part in raw:
                    if isinstance(part, str):
                        parts.append(part)
                    elif isinstance(part, dict) and "text" in part:
                        parts.append(part["text"])
                    elif isinstance(part, dict) and "content" in part:
                        parts.append(str(part["content"]))
                    else:
                        parts.append(str(part))
                text = "".join(parts)
            else:
                text = str(raw)
            logger.info("Agent said: %s", text)
            try:
                data_queue.put_nowait(("agent_speech", text))
            except asyncio.QueueFull:
                logger.warning("Data queue full, dropping agent_speech")

    # 6. Keep running, restarting session when user identity changes.
    # SDK's AgentSession only accepts audio from the first participant it sees;
    # a new user with a different identity requires a fresh process.
    session.on("user_input_transcribed", on_user_transcribed)
    session.on("conversation_item_added", on_conversation_item)

    await session.start(
        agent=agent,
        room=room,
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(),
            audio_output=room_io.AudioOutputOptions(),
            close_on_disconnect=False,
        ),
    )

    logger.info("Agent session started. Listening...")

    # 7. Keep running until user changes or interrupted
    try:
        while not _restart_needed[0]:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        logger.info("Shutting down...")

    if _restart_needed[0]:
        logger.info("User changed, exiting for restart...")
        with contextlib.suppress(Exception):
            await session.aclose()
        await room.disconnect()
        sys.exit(42)  # exit code 42 signals "user changed, restart me"

    # Cleanup on Ctrl+C
    publisher_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await publisher_task
    await session.aclose()
    await room.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
