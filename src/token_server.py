"""
Token server: generates LiveKit access tokens, serves frontend, manages voice config.

Usage:
    python src/token_server.py
    # Server runs on http://localhost:3001
"""

import os
import json
import time
import subprocess
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from pathlib import Path

from dotenv import load_dotenv
from livekit import api

# Load .env
_project_root = Path(__file__).resolve().parent.parent
load_dotenv(_project_root / ".env")

LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "devkey")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "secretsecretsecretsecret1234")
LIVEKIT_URL = os.getenv("LIVEKIT_URL", "ws://localhost:7880")
VOICE_CONFIG_FILE = os.getenv("VOICE_CONFIG_FILE", "/tmp/mimo_voice.txt")
VAD_CONFIG_FILE = os.getenv("VAD_CONFIG_FILE", "/tmp/mimo_vad.json")
LLM_CONFIG_FILE = os.getenv("LLM_CONFIG_FILE", "/tmp/mimo_llm.json")

# ---- Voice presets ----
VOICES = [
    {"id": "冰糖", "language": "中文", "gender": "女性", "label": "冰糖 (中文/女，默认)"},
    {"id": "茉莉", "language": "中文", "gender": "女性", "label": "茉莉 (中文/女)"},
    {"id": "苏打", "language": "中文", "gender": "男性", "label": "苏打 (中文/男)"},
    {"id": "白桦", "language": "中文", "gender": "男性", "label": "白桦 (中文/男)"},
    {"id": "Mia",  "language": "英文", "gender": "女性", "label": "Mia (英文/女)"},
    {"id": "Chloe","language": "英文", "gender": "女性", "label": "Chloe (英文/女)"},
    {"id": "Milo", "language": "英文", "gender": "男性", "label": "Milo (英文/男)"},
    {"id": "Dean", "language": "英文", "gender": "男性", "label": "Dean (英文/男)"},
]


class TokenHandler(BaseHTTPRequestHandler):
    """Handle token requests, voice config, and serve static frontend."""

    # ---- GET ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/token":
            self._handle_token(parsed)
        elif path == "/api/voices":
            self._handle_get_voices()
        elif path == "/api/voice":
            self._handle_get_voice()
        elif path == "/api/vad":
            self._handle_get_vad()
        elif path == "/api/llm":
            self._handle_get_llm()
        elif path in ("/", "/index.html"):
            self._serve_file("web/index.html", "text/html")
        elif path.endswith(".js"):
            self._serve_file("web" + path, "application/javascript")
        elif path.endswith(".css"):
            self._serve_file("web" + path, "text/css")
        else:
            self._404()

    # ---- POST ----
    def do_POST(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/voice":
            self._handle_post_voice()
        elif parsed.path == "/api/vad":
            self._handle_post_vad()
        elif parsed.path == "/api/llm":
            self._handle_post_llm()
        else:
            self._404()

    def do_OPTIONS(self):
        self._cors_headers()

    # ---- Token ----
    def _handle_token(self, parsed):
        params = parse_qs(parsed.query)
        room = params.get("room", ["demo-room"])[0]
        user = params.get("user", ["user-{}".format(int(time.time()))])[0]

        token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
            .with_identity(user) \
            .with_name(user) \
            .with_grants(api.VideoGrants(
                room_join=True, room=room,
                can_publish=True, can_subscribe=True, can_publish_data=True,
            )).to_jwt()

        self._json(200, {
            "token": token,
            "url": LIVEKIT_URL.replace("ws://", "http://"),
            "room": room,
            "user": user,
            "current_voice": _read_voice(),
            "vad": _read_vad_config(),
            "llm": _read_llm_config(),
        })

    # ---- Voice: GET list ----
    def _handle_get_voices(self):
        current = _read_voice()
        result = {
            "voices": VOICES,
            "current_voice": current,
            "filters": {
                "languages": list(set(v["language"] for v in VOICES)),
                "genders": list(set(v["gender"] for v in VOICES)),
            },
        }
        self._json(200, result)

    # ---- Voice: GET current ----
    def _handle_get_voice(self):
        self._json(200, {"voice": _read_voice()})

    # ---- Voice: POST set + restart agent ----
    def _handle_post_voice(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        data = json.loads(body.decode("utf-8") if body else "{}")
        voice = data.get("voice", "")

        if not voice:
            self._json(400, {"error": "voice is required"})
            return

        # Validate voice
        valid_ids = [v["id"] for v in VOICES]
        if voice not in valid_ids:
            self._json(400, {"error": "unknown voice: {}".format(voice)})
            return

        # Write to config file
        try:
            with open(VOICE_CONFIG_FILE, "w") as f:
                f.write(voice)
        except Exception as e:
            self._json(500, {"error": "failed to write config: {}".format(str(e))})
            return

        # Restart agent with new voice
        success = _restart_agent()

        self._json(200, {
            "voice": voice,
            "agent_restarted": success,
        })

    # ---- VAD: GET ----
    def _handle_get_vad(self):
        self._json(200, _read_vad_config())

    # ---- VAD: POST set + restart agent ----
    def _handle_post_vad(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        data = json.loads(body.decode("utf-8") if body else "{}")

        # Read current config, merge new values
        config = _read_vad_config()
        changed = False

        if "min_silence_duration" in data:
            val = float(data["min_silence_duration"])
            if 0.05 <= val <= 5.0:
                if config["min_silence_duration"] != val:
                    config["min_silence_duration"] = val
                    changed = True
            else:
                self._json(400, {"error": "min_silence_duration must be between 0.05 and 5.0"})
                return

        if "min_speech_duration" in data:
            val = float(data["min_speech_duration"])
            if 0.05 <= val <= 5.0:
                if config["min_speech_duration"] != val:
                    config["min_speech_duration"] = val
                    changed = True
            else:
                self._json(400, {"error": "min_speech_duration must be between 0.05 and 5.0"})
                return

        if not changed:
            self._json(200, {"vad": config, "agent_restarted": False, "message": "no change"})
            return

        # Write to config file
        try:
            with open(VAD_CONFIG_FILE, "w") as f:
                json.dump(config, f)
        except Exception as e:
            self._json(500, {"error": "failed to write VAD config: {}".format(str(e))})
            return

        # Restart agent with new VAD config
        success = _restart_agent()

        self._json(200, {
            "vad": config,
            "agent_restarted": success,
        })

    # ---- LLM: GET ----
    def _handle_get_llm(self):
        self._json(200, _read_llm_config())

    # ---- LLM: POST set + restart agent ----
    def _handle_post_llm(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        data = json.loads(body.decode("utf-8") if body else "{}")

        config = _read_llm_config()
        changed = False

        if "thinking_enabled" in data:
            val = bool(data["thinking_enabled"])
            if config["thinking_enabled"] != val:
                config["thinking_enabled"] = val
                changed = True

        if not changed:
            self._json(200, {"llm": config, "agent_restarted": False, "message": "no change"})
            return

        # Write to config file
        try:
            with open(LLM_CONFIG_FILE, "w") as f:
                json.dump(config, f)
        except Exception as e:
            self._json(500, {"error": "failed to write LLM config: {}".format(str(e))})
            return

        # Restart agent with new LLM config
        success = _restart_agent()

        self._json(200, {
            "llm": config,
            "agent_restarted": success,
        })

    # ---- Helpers ----
    def _json(self, status, data):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _404(self):
        self.send_response(404)
        self._cors_headers()
        self.end_headers()
        self.wfile.write(b"Not found")

    def _serve_file(self, filepath, content_type):
        full_path = _project_root / filepath
        try:
            with open(full_path, "rb") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self._cors_headers()
            self.end_headers()
            self.wfile.write(content)
        except FileNotFoundError:
            self._404()

    def log_message(self, format, *args):
        print("[token-server] {} - {}".format(self.address_string(), format % args))


# ---- Agent process management ----
_agent_process = None
_agent_dir = str(_project_root)
_agent_python = str(_project_root / ".venv" / "bin" / "python")
_agent_pid_file = "/tmp/mimo_agent.pid"
_agent_wrapper_pid_file = "/tmp/run_agent_wrapper.pid"
_agent_script = str(_project_root / "scripts" / "run_agent.sh")


def _kill_existing_agent():
    """Kill any running agent by PID file, then by scanning processes.

    Uses four layers of defense:
    1. Kill via stored Popen object
    2. Kill via PID file (read PID, kill process + children)
    3. Scan /proc for any remaining python src.agent processes
    4. Remove stale agent participants from LiveKit room via Server API
    """
    global _agent_process
    import signal as _signal

    # Layer 1: stored Popen object
    if _agent_process is not None:
        try:
            _agent_process.kill()
            _agent_process.wait(timeout=3)
        except Exception:
            pass
        _agent_process = None

    # Layer 2: PID file — read PID and kill process tree
    if os.path.exists(_agent_pid_file):
        try:
            with open(_agent_pid_file) as f:
                pid = int(f.read().strip())
            # Kill children first, then the process itself
            try:
                children = subprocess.check_output(
                    ["pgrep", "-P", str(pid)], timeout=3
                ).decode().strip().split()
                for cpid in children:
                    try:
                        os.kill(int(cpid), _signal.SIGKILL)
                    except OSError:
                        pass
            except Exception:
                pass
            try:
                os.kill(pid, _signal.SIGKILL)
            except OSError:
                pass
        except Exception:
            pass
        try:
            os.remove(_agent_pid_file)
        except OSError:
            pass

    # Layer 3: scan for any remaining agent processes
    try:
        result = subprocess.check_output(
            ["pgrep", "-f", "python.*src\\.agent"], timeout=3
        ).decode().strip()
        if result:
            for pid in result.split():
                try:
                    os.kill(int(pid), _signal.SIGKILL)
                except OSError:
                    pass
    except Exception:
        pass

    import time as _time
    _time.sleep(1)

    # Layer 4: remove stale agent participants from LiveKit room.
    # Killing the process does NOT immediately remove the participant from
    # the LiveKit room — the server keeps the session alive for a timeout.
    # Stale participants confuse AgentSession track management.
    _cleanup_livekit_room()


def _cleanup_livekit_room():
    """Remove stale mimo-agent-* participants from the LiveKit room via Server API.

    This is the critical layer that the PID-based kill cannot handle:
    when the agent process dies, its LiveKit room session persists until
    the server's participant timeout (typically 15-30s). This stale
    participant causes the next AgentSession to malfunction.
    """
    http_url = LIVEKIT_URL.replace("ws://", "http://")
    try:
        from livekit import api as _api
        import requests as _requests

        room_name = os.getenv("ROOM_NAME", "demo-room")
        admin_token = _api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
            .with_identity("admin-cleaner") \
            .with_grants(_api.VideoGrants(room_admin=True, room=room_name)) \
            .to_jwt()

        headers = {
            "Authorization": f"Bearer {admin_token}",
            "Content-Type": "application/json",
        }

        # List participants
        list_url = f"{http_url}/twirp/livekit.RoomService/ListParticipants"
        resp = _requests.post(list_url, headers=headers,
                            json={"room": room_name}, timeout=10)
        if resp.status_code != 200:
            print(f"[token-server] Failed to list room participants: {resp.status_code}")
            return

        data = resp.json()
        participants = data.get("participants", [])

        for p in participants:
            identity = p.get("identity", "")
            if identity.startswith("mimo-agent-"):
                print(f"[token-server] Removing stale agent participant: {identity}")
                remove_url = f"{http_url}/twirp/livekit.RoomService/RemoveParticipant"
                rm_resp = _requests.post(
                    remove_url, headers=headers,
                    json={"room": room_name, "identity": identity},
                    timeout=10,
                )
                if rm_resp.status_code == 200:
                    print(f"[token-server] Successfully removed {identity}")
                else:
                    print(f"[token-server] Failed to remove {identity}: {rm_resp.status_code}")
    except Exception as e:
        print(f"[token-server] LiveKit room cleanup failed: {e}")


def _restart_agent():
    """Kill existing agent and start a new one."""
    global _agent_process

    _kill_existing_agent()

    # Start new agent via wrapper script (auto-restarts on user change)
    try:
        _agent_process = subprocess.Popen(
            ["bash", _agent_script],
            cwd=_agent_dir,
            env={**os.environ, "MIMOAPIKEY": os.getenv("MIMOAPIKEY", ""),
                 "ROOM_NAME": "demo-room",
                 "VAD_CONFIG_FILE": VAD_CONFIG_FILE,
                 "LLM_CONFIG_FILE": LLM_CONFIG_FILE},
            stdout=open("/tmp/agent.log", "a"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        # Allow time for the wrapper to start and the agent to initialize
        import time as _time
        _time.sleep(5)
        # Read the actual agent PID from the PID file (written by agent itself)
        if os.path.exists(_agent_pid_file):
            with open(_agent_pid_file) as f:
                print("[token-server] Agent PID: {}".format(f.read().strip()))
        return _agent_process.poll() is None
    except Exception as e:
        print("[token-server] Failed to restart agent: {}".format(e))
        return False


def _read_voice():
    """Read current voice from config file."""
    try:
        if os.path.exists(VOICE_CONFIG_FILE):
            with open(VOICE_CONFIG_FILE) as f:
                v = f.read().strip()
                if v:
                    return v
    except Exception:
        pass
    return "冰糖"


def _read_vad_config():
    """Read VAD config from JSON file, returning defaults if not found."""
    defaults = {"min_silence_duration": 0.25, "min_speech_duration": 0.3}
    try:
        if os.path.exists(VAD_CONFIG_FILE):
            with open(VAD_CONFIG_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for k in defaults:
                        if k in data and isinstance(data[k], (int, float)):
                            defaults[k] = float(data[k])
    except Exception:
        pass
    return defaults


def _read_llm_config():
    """Read LLM config from JSON file, returning defaults if not found."""
    defaults = {"thinking_enabled": False}
    try:
        if os.path.exists(LLM_CONFIG_FILE):
            with open(LLM_CONFIG_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for k in defaults:
                        if k in data:
                            defaults[k] = bool(data[k])
    except Exception:
        pass
    return defaults


def main():
    port = int(os.getenv("TOKEN_SERVER_PORT", "3001"))
    server = HTTPServer(("0.0.0.0", port), TokenHandler)
    print("Token server running at http://localhost:{}".format(port))
    print("Voice config file: {}".format(VOICE_CONFIG_FILE))
    print("Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        _kill_existing_agent()
        server.shutdown()


if __name__ == "__main__":
    main()
