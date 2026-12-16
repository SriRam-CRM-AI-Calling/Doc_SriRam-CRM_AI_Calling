import pytest

pytest.skip("Legacy tests are collected in M0 but are not wired until M6.", allow_module_level=True)

import asyncio
import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import g711
from media_bridge import CallMediaBridge
from voicelink_client import VoiceLinkClient, national_number, voicelink_did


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


def text(payload):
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

    def test_matches_audioop_when_available(self):
        try:
            import audioop
        except ImportError:
            self.skipTest("audioop not available")
        for sample in range(-32768, 32768, 7):
            raw = sample.to_bytes(2, "little", signed=True)
            self.assertEqual(audioop.lin2ulaw(raw, 2)[0], g711.linear_to_ulaw(sample))
            self.assertEqual(audioop.lin2alaw(raw, 2)[0], g711.linear_to_alaw(sample))


class VoiceLinkBridgeTest(unittest.IsolatedAsyncioTestCase):
    async def test_voicelink_frames_convert_to_ulaw_and_back(self):
        ulaw_frame = bytes(range(160))
        alaw_frame = g711.from_ulaw(ulaw_frame, "alaw")
        start = text({"event": "start", "start": {"stream_sid": "S1", "call_sid": "C1",
                      "media_format": {"encoding": "audio/alaw", "sample_rate": "8000"},
                      "custom_parameters": json.dumps({"campaign_id": "7"})}})
        media = text({"event": "media", "streamSid": "S1",
                      "media": {"track": "inbound", "payload": base64.b64encode(alaw_frame).decode()}})
        echo = text({"event": "media", "media": {"track": "outbound", "payload": base64.b64encode(alaw_frame).decode()}})
        stop = text({"event": "stop", "stop": {"callSid": "C1"}})
        socket = FakeSocket([media, echo, stop])
        started = []

        async def on_start(data, call_sid):
            started.append(call_sid)

        bridge = CallMediaBridge(socket, on_start=on_start, dialect="voicelink", prefetched=[start])
        await bridge.reader()
        self.assertEqual(started, ["C1"])
        self.assertEqual(bridge.stream_id, "S1")
        self.assertEqual(bridge.media_format, "alaw")
        self.assertEqual(bridge.custom_parameters, {"campaign_id": "7"})
        self.assertTrue(bridge.carrier_stopped)
        self.assertEqual(bridge.input_queue.qsize(), 1)  # the outbound echo is ignored
        _, frame, _ = bridge.input_queue.get_nowait()
        self.assertEqual(frame, g711.to_ulaw(alaw_frame, "alaw"))

        bridge.active = True  # the stop above ended the reader; reuse the bridge for output
        writer = asyncio.create_task(bridge.output_worker())
        expected = g711.from_ulaw(ulaw_frame, "alaw")
        await bridge.send_audio(ulaw_frame)
        spoken = []
        for _ in range(100):
            spoken = [m for m in socket.sent if m.get("event") == "media"
                      and base64.b64decode(m["media"]["payload"]) == expected]
            if spoken:
                break
            await asyncio.sleep(0.01)
        writer.cancel()
        self.assertTrue(spoken)
        self.assertEqual(spoken[0]["stream_sid"], "S1")

        await bridge.clear_audio()
        self.assertEqual(socket.sent[-1], {"event": "clear", "stream_sid": "S1", "streamSid": "S1"})

    async def test_voicelink_idle_stream_sends_silence_until_agent_speaks(self):
        start = text({"event": "start", "start": {"stream_sid": "S2", "call_sid": "C2",
                      "media_format": {"encoding": "audio/alaw", "sample_rate": 8000}}})
        socket = FakeSocket()
        bridge = CallMediaBridge(socket, dialect="voicelink", prefetched=[start])
        reader = asyncio.create_task(bridge.reader())
        writer = asyncio.create_task(bridge.output_worker())
        await asyncio.sleep(0.12)
        reader.cancel(); writer.cancel()
        silence = g711.from_ulaw(b"\xff" * 160, "alaw")
        frames = [m for m in socket.sent if m.get("event") == "media"]
        self.assertGreaterEqual(len(frames), 3)
        self.assertTrue(all(base64.b64decode(m["media"]["payload"]) == silence for m in frames))
        self.assertEqual(frames[0]["streamSid"], "S2")
        self.assertFalse(bridge.is_playing())

    async def test_vobiz_idle_stream_stays_silent(self):
        start = text({"event": "start", "start": {"streamId": "V2", "callSid": "C3"}})
        socket = FakeSocket()
        bridge = CallMediaBridge(socket)
        socket.incoming.put_nowait(start)
        reader = asyncio.create_task(bridge.reader())
        writer = asyncio.create_task(bridge.output_worker())
        await asyncio.sleep(0.08)
        reader.cancel(); writer.cancel()
        self.assertEqual(socket.sent, [])

    async def test_vobiz_dialect_is_unchanged(self):
        start = text({"event": "start", "start": {"streamId": "V1", "callSid": "C9"}})
        socket = FakeSocket([start, text({"event": "stop"})])
        bridge = CallMediaBridge(socket)
        await bridge.reader()
        await bridge.clear_audio()
        self.assertEqual(socket.sent[-1], {"event": "clearAudio", "streamId": "V1"})


class VoiceLinkClientTest(unittest.IsolatedAsyncioTestCase):
    def test_number_formats(self):
        self.assertEqual(voicelink_did("+91 94849 50416"), "919484950416")
        self.assertEqual(voicelink_did("9484950416"), "919484950416")
        self.assertEqual(national_number("+919812345678"), ("9812345678", "91"))
        self.assertEqual(national_number("09812345678"), ("9812345678", "91"))

    async def test_add_lead_sends_national_number_and_string_params(self):
        class Cfg:
            VOICELINK_API_TOKEN = "t" * 20
            VOICELINK_CLIENT_ID = "0560"
            VOICELINK_ENV = "uat"
            VOICELINK_API_BASE_URL = ""
        client = VoiceLinkClient(Cfg())
        calls = []

        async def fake_request(method, path, *, params=None, body=None, retries=1):
            calls.append((method, path, body))
            return {"outbound_queue_id": 42}

        client._request = fake_request
        self.assertEqual(client.client_id, 560)
        self.assertIn("voicelinkuat", client.base_url)
        result = await client.add_lead(did_number="+919484950416", customer_number="+919812345678",
                                       websocket_url="wss://x/ws", webhook_url="https://x/hook",
                                       custom_parameters={"lead_id": "5"})
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["outbound_queue_id"], 42)
        method, path, body = calls[0]
        self.assertEqual((method, path), ("POST", "/v1/add_lead"))
        self.assertEqual(body["customer_number"], "9812345678")
        self.assertEqual(body["country_code"], "91")
        self.assertEqual(body["did_number"], "919484950416")
        self.assertEqual(json.loads(body["custom_parameters"]), {"lead_id": "5"})
        # call_limit made VoiceLink clear answered calls after ~1 s; never send it.
        self.assertNotIn("call_limit", body)

    async def test_refusal_is_a_definite_rejection_but_lost_response_is_unknown(self):
        from voicelink_client import VoiceLinkError

        class Cfg:
            VOICELINK_API_TOKEN = "t" * 20
            VOICELINK_CLIENT_ID = "1"
        client = VoiceLinkClient(Cfg())
        args = {
            "did_number": "+919484950416",
            "customer_number": "9812345678",
            "websocket_url": "wss://x",
            "webhook_url": "https://x",
        }

        async def refused(*a, **k):
            raise VoiceLinkError("VoiceLink rejected /v1/add_lead (HTTP 402). Insufficient wallet balance.")
        client._request = refused
        result = await client.add_lead(**args)
        # Callers treat {"error"} without "data" as an unconfirmed dial.
        self.assertFalse(result["accepted_unknown"])
        self.assertIn("data", result)

        async def lost(*a, **k):
            raise VoiceLinkError("VoiceLink unreachable for /v1/add_lead: TimeoutError")
        client._request = lost
        result = await client.add_lead(**args)
        self.assertTrue(result["accepted_unknown"])
        self.assertNotIn("data", result)

    async def test_add_lead_rejects_bad_number_without_calling(self):
        class Cfg:
            VOICELINK_API_TOKEN = "t" * 20
            VOICELINK_CLIENT_ID = "1"
        client = VoiceLinkClient(Cfg())
        result = await client.add_lead(did_number="123", customer_number="9812345678",
                                       websocket_url="wss://x", webhook_url="https://x")
        self.assertFalse(result["success"])


if __name__ == "__main__":
    unittest.main()
