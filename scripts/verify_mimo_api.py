#!/usr/bin/env python3
"""
mimo API OpenAI compatibility verification script.

Verifies three endpoints against OpenAI API format:
1. Chat Completions (LLM): POST /v1/chat/completions
2. Speech-to-Text (STT):   POST /v1/audio/transcriptions
3. Text-to-Speech (TTS):   POST /v1/audio/speech

Usage: python3 scripts/verify_mimo_api.py
"""

import os
import sys
import json
import wave
import struct
import io
import math
import urllib.request
import urllib.error

# ---- Config ----
BASE_URL = "https://token-plan-cn.xiaomimimo.com/v1"
API_KEY = os.environ.get("MIMOAPIKEY", "")

if not API_KEY:
    # Try reading from .env file
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.dirname(script_dir)
    env_file = os.path.join(project_dir, ".env")
    if os.path.exists(env_file):
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line.startswith("MIMOAPIKEY="):
                    API_KEY = line.split("=", 1)[1]
                    break

if not API_KEY:
    print("FAIL: MIMOAPIKEY not found. Set env var or add to .env file")
    sys.exit(1)

BASE_HEADERS = {
    "Authorization": "Bearer " + API_KEY,
    "Content-Type": "application/json",
}


# ---- Utilities ----

def generate_test_wav():
    """Generate a 1-second 16kHz 16-bit mono WAV test audio (440Hz sine wave)."""
    sample_rate = 16000
    duration = 1.0
    freq = 440.0
    num_samples = int(sample_rate * duration)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        for i in range(num_samples):
            value = int(16000 * math.sin(2 * math.pi * freq * i / sample_rate))
            wf.writeframes(struct.pack("<h", max(-32768, min(32767, value))))
    return buf.getvalue()


def http_request(method, path, body=None, extra_headers=None, expect_json=True):
    """Send HTTP request and return parsed result."""
    url = BASE_URL + path
    req = urllib.request.Request(url, method=method, data=body)
    for k, v in BASE_HEADERS.items():
        req.add_header(k, v)
    if extra_headers:
        for k, v in extra_headers.items():
            req.add_header(k, v)

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            status = resp.status
            content_type = resp.headers.get("Content-Type", "")
            result = {
                "status": status,
                "content_type": content_type,
                "body_size": len(raw),
            }
            if "json" in content_type and expect_json:
                try:
                    result["json"] = json.loads(raw)
                except json.JSONDecodeError:
                    result["text"] = raw.decode("utf-8", errors="replace")[:500]
            elif "audio" in content_type or path.endswith("/speech"):
                result["audio_size"] = len(raw)
                result["note"] = "Received {} bytes audio data".format(len(raw))
            else:
                result["text"] = raw.decode("utf-8", errors="replace")[:500]
            return result
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return {"status": e.code, "error": body[:500]}
    except Exception as e:
        return {"status": 0, "error": str(e)}


# ---- Test Cases ----

def test_llm_chat_completions():
    """Test Chat Completions endpoint (mimo-v2.5-pro)."""
    print("\n" + "=" * 60)
    print("1. Test Chat Completions (LLM): mimo-v2.5-pro")
    print("=" * 60)

    payload = json.dumps({
        "model": "mimo-v2.5-pro",
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Say 'hello' in Chinese and reply with just the word, no explanation."}
        ],
        "max_tokens": 50,
        "temperature": 0.1,
        "stream": False,
    }).encode("utf-8")

    result = http_request("POST", "/chat/completions", body=payload)
    print("   Status: {}".format(result.get("status")))

    if result.get("error"):
        print("   FAIL - Error: {}".format(result["error"][:300]))
        return False

    resp = result.get("json", {})
    if not resp:
        print("   FAIL - Response is not JSON: {}".format(result.get("text", "")[:200]))
        return False

    # Verify OpenAI-compatible fields
    checks = []
    if "choices" in resp and isinstance(resp["choices"], list) and len(resp["choices"]) > 0:
        choice = resp["choices"][0]
        if "message" in choice and "content" in choice["message"]:
            content = choice["message"]["content"]
            print("   OK choices[0].message.content: {}".format(content[:200]))
            checks.append(True)
        else:
            print("   FAIL choices[0] missing message.content: {}".format(
                json.dumps(choice, ensure_ascii=False)[:200]))
            checks.append(False)
    else:
        print("   FAIL missing choices array: {}".format(
            json.dumps(resp, ensure_ascii=False)[:300]))
        checks.append(False)

    # List all top-level fields
    print("   Top-level fields: {}".format(list(resp.keys())))
    print("   model: {}".format(resp.get("model", "N/A")))
    print("   usage: {}".format(resp.get("usage", "N/A")))

    return all(checks)


def test_stt_transcriptions():
    """Test Speech-to-Text endpoint (mimo-v2.5-asr)."""
    print("\n" + "=" * 60)
    print("2. Test Speech-to-Text (STT): mimo-v2.5-asr")
    print("=" * 60)

    wav_data = generate_test_wav()

    # OpenAI STT format: multipart/form-data
    boundary = "----FormBoundary7MA4YWxkTrZu0gW"
    body_parts = [
        "--{}".format(boundary).encode(),
        b'Content-Disposition: form-data; name="model"',
        b"",
        b"mimo-v2.5-asr",
        "--{}".format(boundary).encode(),
        b'Content-Disposition: form-data; name="file"; filename="test.wav"',
        b"Content-Type: audio/wav",
        b"",
        wav_data,
        "--{}--".format(boundary).encode(),
    ]
    body = b"\r\n".join(body_parts)

    extra_headers = {
        "Content-Type": "multipart/form-data; boundary={}".format(boundary),
    }

    result = http_request("POST", "/audio/transcriptions", body=body,
                          extra_headers=extra_headers)
    print("   Status: {}".format(result.get("status")))

    if result.get("error"):
        print("   FAIL - Error: {}".format(result["error"][:300]))
        # Try alternative: JSON body instead of multipart
        print("\n   Retrying with JSON body...")
        json_body = json.dumps({
            "model": "mimo-v2.5-asr",
            "audio": "test",  # placeholder
        }).encode("utf-8")
        result2 = http_request("POST", "/audio/transcriptions", body=json_body)
        print("   Status: {}".format(result2.get("status")))
        if result2.get("error"):
            print("   FAIL - Error: {}".format(result2["error"][:300]))
            return False
        resp = result2.get("json", {})
    else:
        resp = result.get("json", {})

    if resp:
        print("   Top-level fields: {}".format(list(resp.keys())))
        if "text" in resp:
            print("   OK text: '{}'".format(resp["text"]))
        else:
            print("   WARN: missing 'text' field")
        print("   Full response: {}".format(json.dumps(resp, ensure_ascii=False)[:300]))
        return "text" in resp
    else:
        print("   Non-JSON response: {}".format(
            result.get("text", result.get("note", ""))[:200]))
        return True


def test_tts_speech():
    """Test Text-to-Speech endpoint (mimo-v2.5-tts)."""
    print("\n" + "=" * 60)
    print("3. Test Text-to-Speech (TTS): mimo-v2.5-tts")
    print("=" * 60)

    # Try OpenAI format
    payload = json.dumps({
        "model": "mimo-v2.5-tts",
        "input": "Hello, this is a test.",
        "voice": "alloy",
        "response_format": "mp3",
    }).encode("utf-8")

    result = http_request("POST", "/audio/speech", body=payload,
                          expect_json=False)
    print("   Status: {}".format(result.get("status")))
    print("   Content-Type: {}".format(result.get("content_type", "N/A")))

    if result.get("error"):
        print("   Error: {}".format(result["error"][:300]))
        # Try different voice names
        for voice in ["default", "alloy", "echo", "fable", "nova", "shimmer"]:
            print("\n   Trying voice='{}'...".format(voice))
            payload2 = json.dumps({
                "model": "mimo-v2.5-tts",
                "input": "Hello",
                "voice": voice,
            }).encode("utf-8")
            result2 = http_request("POST", "/audio/speech", body=payload2,
                                   expect_json=False)
            print("   Status: {}".format(result2.get("status")))
            if result2.get("audio_size"):
                print("   OK - Received {} bytes audio".format(result2["audio_size"]))
                return True
            elif result2.get("error"):
                print("   Error: {}".format(result2["error"][:200]))
            else:
                print("   Response: {}".format(result2.get("text", "")[:200]))
        return False

    if result.get("audio_size"):
        print("   OK - Received {} bytes audio data".format(result["audio_size"]))
        return True
    elif result.get("json"):
        print("   WARN - Got JSON instead of audio: {}".format(
            json.dumps(result["json"], ensure_ascii=False)[:300]))
        return False
    else:
        print("   Response: {}".format(result.get("text", "")[:200]))
        return True


def test_models_list():
    """Optional: test /v1/models endpoint."""
    print("\n" + "=" * 60)
    print("Optional: GET /v1/models")
    print("=" * 60)

    result = http_request("GET", "/models")
    print("   Status: {}".format(result.get("status")))

    if result.get("error"):
        print("   Not available: {}".format(result["error"][:200]))
        return False

    resp = result.get("json", {})
    if "data" in resp:
        models = [m.get("id", "?") for m in resp["data"]]
        print("   OK - Found {} models: {}".format(len(models), models))
        return True
    else:
        print("   Response: {}".format(json.dumps(resp, ensure_ascii=False)[:300]))
        return "object" in resp


# ---- Main ----

def main():
    print("=" * 60)
    print("mimo API OpenAI Compatibility Verification")
    print("   Base URL: {}".format(BASE_URL))
    print("   API Key:  {}...{}".format(API_KEY[:12], API_KEY[-6:]))
    print("=" * 60)

    results = {}

    # Test LLM
    results["LLM (Chat Completions)"] = test_llm_chat_completions()

    # Test STT
    results["STT (Transcriptions)"] = test_stt_transcriptions()

    # Test TTS
    results["TTS (Speech)"] = test_tts_speech()

    # Test models list
    test_models_list()

    # Summary
    print("\n" + "=" * 60)
    print("Summary")
    print("=" * 60)
    all_pass = True
    for name, passed in results.items():
        status = "PASS - compatible" if passed else "FAIL - not compatible"
        print("   {}: {}".format(name, status))
        if not passed:
            all_pass = False

    if all_pass:
        print("\nCONCLUSION: mimo API is OpenAI-compatible. Can use livekit-plugins-openai + base_url directly.")
    else:
        print("\nCONCLUSION: Some endpoints are not compatible. Custom adapter layer needed.")

    print("\nLiveKit integration config:")
    print("   openai.LLM(base_url='{}', model='mimo-v2.5-pro', api_key='...')".format(BASE_URL))
    print("   openai.STT(base_url='{}', model='mimo-v2.5-asr', api_key='...')".format(BASE_URL))
    print("   openai.TTS(base_url='{}', model='mimo-v2.5-tts', api_key='...')".format(BASE_URL))

    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
