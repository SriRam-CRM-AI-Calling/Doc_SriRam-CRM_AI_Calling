"""Vertex AI Gemini Live bidirectional audio session over WebSocket."""

import asyncio
import base64
import contextlib
import json
import logging
import os
import time
from array import array
from collections.abc import Awaitable, Callable
from pathlib import Path

import aiohttp
from app.core.config import settings
from app.voice.g711 import ULAW_TO_LINEAR, linear_to_ulaw
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

logger = logging.getLogger("doc_crm.live_session")

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def ulaw8k_to_pcm16k(ulaw_bytes: bytes) -> bytes:
    """Convert 8 kHz 8-bit G.711 mu-law to 16 kHz 16-bit little-endian PCM."""
    if not ulaw_bytes:
        return b""
    lut = ULAW_TO_LINEAR
    samples = [lut[b] for b in ulaw_bytes]
    out = array("h")
    n = len(samples)
    for i, s1 in enumerate(samples):
        s2 = samples[i + 1] if i + 1 < n else s1
        out.append(s1)
        out.append((s1 + s2) // 2)
    return out.tobytes()


def pcm24k_to_ulaw8k(pcm24k_bytes: bytes) -> bytes:
    """Downsample 24 kHz 16-bit PCM to 8 kHz 8-bit G.711 mu-law."""
    if not pcm24k_bytes:
        return b""
    pcm24k_bytes = pcm24k_bytes[: len(pcm24k_bytes) - (len(pcm24k_bytes) % 2)]
    samples = array("h")
    samples.frombytes(pcm24k_bytes)
    n = len(samples)
    out = bytearray()
    for i in range(0, n - 2, 3):
        avg = (samples[i] + samples[i + 1] + samples[i + 2]) // 3
        out.append(linear_to_ulaw(avg))
    return bytes(out)


async def _fetch_vertex_access_token() -> str:
    cred_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not cred_path or not Path(cred_path).is_file():
        raise RuntimeError("GOOGLE_APPLICATION_CREDENTIALS file is not configured")
    creds = json.loads(Path(cred_path).read_text(encoding="utf-8"))
    client_email = str(creds.get("client_email") or "").strip()
    private_key_pem = str(creds.get("private_key") or "").strip()
    if not client_email or not private_key_pem:
        raise RuntimeError("Invalid Vertex AI service account credentials")

    now = int(time.time())
    b64 = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
    header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
    claims = b64(
        json.dumps(
            {
                "iss": client_email,
                "scope": "https://www.googleapis.com/auth/cloud-platform",
                "aud": GOOGLE_TOKEN_URL,
                "exp": now + 3600,
                "iat": now,
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr]
    assertion = f"{header}.{claims}.{b64(sig)}"

    timeout = aiohttp.ClientTimeout(total=10)
    async with (
        aiohttp.ClientSession(timeout=timeout) as session,
        session.post(
            GOOGLE_TOKEN_URL,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            allow_redirects=False,
        ) as resp,
    ):
        if resp.status != 200:
            raise RuntimeError(f"Google OAuth token exchange failed ({resp.status})")
        payload = await resp.json()
        token = str(payload.get("access_token") or "")
        if not token:
            raise RuntimeError("Google OAuth response missing access_token")
        return token


class GeminiLiveSession:
    """Manages a live Vertex AI Gemini BidiGenerateContent WebSocket session."""

    def __init__(
        self,
        *,
        system_prompt: str,
        tool_definitions: list[dict],
        tool_executor: Callable[[str, dict], Awaitable[dict]],
        on_agent_audio: Callable[[bytes], Awaitable[None]],
        on_barge_in: Callable[[], Awaitable[None]] | None = None,
        on_transcript_turn: Callable[[str, str], None] | None = None,
    ) -> None:
        self.system_prompt = system_prompt
        self.tool_definitions = tool_definitions
        self.tool_executor = tool_executor
        self.on_agent_audio = on_agent_audio
        self.on_barge_in = on_barge_in
        self.on_transcript_turn = on_transcript_turn
        self._http: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._recv_task: asyncio.Task | None = None
        self._closed = False

    async def start(self) -> None:
        project = settings.GOOGLE_CLOUD_PROJECT.strip()
        location = settings.GOOGLE_CLOUD_LOCATION.strip() or "asia-south1"
        model_id = settings.GEMINI_MODEL.strip()
        if not project:
            raise RuntimeError("GOOGLE_CLOUD_PROJECT must be set for Gemini Live voice calls")
        token = await _fetch_vertex_access_token()
        ws_url = (
            f"wss://{location}-aiplatform.googleapis.com/ws/"
            "google.cloud.aiplatform.v1.LlmBidiService/BidiGenerateContent"
        )
        self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30, sock_read=None))
        self._ws = await self._http.ws_connect(
            ws_url, headers={"Authorization": f"Bearer {token}"}, heartbeat=20
        )
        setup_msg = {
            "setup": {
                "model": f"projects/{project}/locations/{location}/publishers/google/models/{model_id}",
                "generation_config": {"response_modalities": ["AUDIO"]},
                "system_instruction": {"parts": [{"text": self.system_prompt}]},
                "tools": [{"function_declarations": self.tool_definitions}],
            }
        }
        await self._ws.send_json(setup_msg)
        self._recv_task = asyncio.create_task(self._receive_loop())

    async def send_caller_audio(self, ulaw_audio: bytes) -> None:
        if self._closed or self._ws is None or self._ws.closed or not ulaw_audio:
            return
        pcm16k = ulaw8k_to_pcm16k(ulaw_audio)
        if not pcm16k:
            return
        await self._ws.send_json(
            {
                "realtime_input": {
                    "media_chunks": [
                        {
                            "mime_type": "audio/pcm;rate=16000",
                            "data": base64.b64encode(pcm16k).decode("ascii"),
                        }
                    ]
                }
            }
        )

    async def _receive_loop(self) -> None:
        if self._ws is None:
            return
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await self._handle_server_message(json.loads(msg.data))
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("gemini_live_receive_failed")

    async def _handle_server_message(self, data: dict) -> None:
        sc = data.get("serverContent") or data.get("server_content") or {}
        if sc.get("interrupted") and self.on_barge_in is not None:
            await self.on_barge_in()
        in_tx = (sc.get("inputTranscription") or sc.get("input_transcription") or {}).get("text")
        if in_tx and self.on_transcript_turn is not None:
            self.on_transcript_turn("patient", str(in_tx))
        out_tx = (sc.get("outputTranscription") or sc.get("output_transcription") or {}).get("text")
        if out_tx and self.on_transcript_turn is not None:
            self.on_transcript_turn("ai", str(out_tx))

        model_turn = sc.get("modelTurn") or sc.get("model_turn") or {}
        for part in model_turn.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                raw_pcm = base64.b64decode(inline["data"])
                ulaw = pcm24k_to_ulaw8k(raw_pcm)
                if ulaw:
                    await self.on_agent_audio(ulaw)
            elif part.get("text") and self.on_transcript_turn is not None:
                self.on_transcript_turn("ai", str(part["text"]))

        tool_call = data.get("toolCall") or data.get("tool_call") or {}
        calls = tool_call.get("functionCalls") or tool_call.get("function_calls") or []
        if calls and self._ws is not None and not self._ws.closed:
            responses = []
            for fc in calls:
                fn_name = str(fc.get("name") or "")
                fn_args = fc.get("args") or {}
                res = await self.tool_executor(fn_name, fn_args)
                responses.append({"id": fc.get("id"), "name": fn_name, "response": res})
            await self._ws.send_json({"tool_response": {"function_responses": responses}})

    async def close(self) -> None:
        self._closed = True
        if self._recv_task is not None:
            self._recv_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._recv_task
            self._recv_task = None
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        self._ws = None
        if self._http is not None:
            await self._http.close()
            self._http = None
