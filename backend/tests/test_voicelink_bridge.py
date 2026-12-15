import asyncio
import base64
import json
import unittest

from app.voice import g711
from app.voice.media_bridge import CallMediaBridge
from app.voice.voicelink_client import (
    VoiceLinkClient,
    VoiceLinkError,
    national_number,
    voicelink_did,
)


class FakeSocket:
    def __init__(self, messages=()):
        self.incoming = asyncio.Queue()
        for message in messages:
            self.incoming.put_nowait(message)
        self.sent = []

    async def receive(self):
        return await self.incoming.get()

    async def send_text(self, text):
        self.sent.append(json.loads(text))


def _ws_text(payload: dict) -> dict:
    return {"type": "websocket.receive", "text": json.dumps(payload)}


class G711Test(unittest.TestCase):
    def test_alaw_round_trip_is_stable(self):
        ulaw = bytes(range(256))
        once = g711.to_ulaw(g711.from_ulaw(ulaw, "alaw"), "alaw")
        self.assertEqual(once, g711.to_ulaw(g711.from_ulaw(once, "alaw"), "alaw"))

    def test_linear_sizes(self):
        frame = bytes(160)
        self.assertEqual(len(g711.from_ulaw(frame, "l16")), 320)
        self.assertEqual(len(g711.from_ulaw(frame, "l16_16k")), 640)
        self.assertEqual(len(g711.to_ulaw(bytes(640), "l16_16k")), 160)

    def test_formats(self):
        self.assertEqual(g711.normalize_format("audio/alaw", "8000"), "alaw")
        self.assertEqual(g711.normalize_format("audio/x-mulaw", 8000), "ulaw")
        self.assertEqual(g711.normalize_format("audio/l16", 16000), "l16_16k")
        with self.assertRaises(ValueError):
            g711.normalize_format("audio/opus", 48000)


class VoiceLinkBridgeTest(unittest.IsolatedAsyncioTestCase):
    async def test_voicelink_frames_convert_to_ulaw_and_back(self):
        ulaw_frame = bytes(range(160))
        alaw_frame = g711.from_ulaw(ulaw_frame, "alaw")
        start = _ws_text(
            {
                "event": "start",
                "start": {
                    "stream_sid": "S1",
                    "call_sid": "C1",
                    "media_format": {"encoding": "audio/alaw", "sample_rate": "8000"},
                    "custom_parameters": json.dumps({"campaign_id": "7"}),
                },
            }
        )
        media = _ws_text(
            {
                "event": "media",
                "streamSid": "S1",
                "media": {"track": "inbound", "payload": base64.b64encode(alaw_frame).decode()},
            }
        )
        echo = _ws_text(
            {
                "event": "media",
                "media": {"track": "outbound", "payload": base64.b64encode(alaw_frame).decode()},
            }
        )
        stop = _ws_text({"event": "stop", "stop": {"callSid": "C1"}})
        socket = FakeSocket([media, echo, stop])
        started = []

        async def on_start(_data, call_sid):
            started.append(call_sid)

        bridge = CallMediaBridge(socket, on_start=on_start, dialect="voicelink", prefetched=[start])
        await bridge.reader()
        self.assertEqual(started, ["C1"])
        self.assertEqual(bridge.stream_id, "S1")
        self.assertEqual(bridge.media_format, "alaw")
        self.assertEqual(bridge.custom_parameters, {"campaign_id": "7"})
        self.assertTrue(bridge.carrier_stopped)
        self.assertEqual(bridge.input_queue.qsize(), 1)
        _, frame, _ = bridge.input_queue.get_nowait()
        self.assertEqual(frame, g711.to_ulaw(alaw_frame, "alaw"))

        bridge.active = True
        writer = asyncio.create_task(bridge.output_worker())
        expected = g711.from_ulaw(ulaw_frame, "alaw")
        await bridge.send_audio(ulaw_frame)
        spoken = []
        for _ in range(100):
            spoken = [
                m
                for m in socket.sent
                if m.get("event") == "media"
                and base64.b64decode(m["media"]["payload"]) == expected
            ]
            if spoken:
                break
            await asyncio.sleep(0.01)
        writer.cancel()
        self.assertTrue(spoken)
        self.assertEqual(spoken[0]["stream_sid"], "S1")

        await bridge.clear_audio()
        self.assertEqual(socket.sent[-1], {"event": "clear", "stream_sid": "S1", "streamSid": "S1"})


class VoiceLinkClientTest(unittest.IsolatedAsyncioTestCase):
    def test_number_formats(self):
        self.assertEqual(voicelink_did("+91 94849 50416"), "919484950416")
        self.assertEqual(voicelink_did("9484950416"), "919484950416")
        self.assertEqual(national_number("+919812345678"), ("9812345678", "91"))
        self.assertEqual(national_number("09812345678"), ("9812345678", "91"))

    async def test_add_lead_and_error_semantics(self):
        class Cfg:
            VOICELINK_API_TOKEN = "t" * 20
            VOICELINK_CLIENT_ID = "0560"
            VOICELINK_ENV = "uat"
            VOICELINK_API_BASE_URL = ""

        client = VoiceLinkClient(Cfg())

        async def fake_request(_method, _path, *, params=None, body=None, retries=1):
            return {"outbound_queue_id": 42}

        client._request = fake_request
        result = await client.add_lead(
            did_number="+919484950416",
            customer_number="+919812345678",
            websocket_url="wss://x/ws",
            webhook_url="https://x/hook",
            custom_parameters={"lead_id": "5"},
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["outbound_queue_id"], 42)

        async def refused(*_a, **_k):
            raise VoiceLinkError("VoiceLink rejected /v1/add_lead (HTTP 402).")

        client._request = refused
        res_refused = await client.add_lead(
            did_number="+919484950416",
            customer_number="9812345678",
            websocket_url="wss://x",
            webhook_url="https://x",
        )
        self.assertFalse(res_refused["accepted_unknown"])
