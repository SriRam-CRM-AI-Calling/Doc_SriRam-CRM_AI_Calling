"""Ordered telephone media queues, independent of provider setup and network writes."""
import asyncio
import base64
import json
import logging
import time

try:
    from app.voice.g711 import from_ulaw, normalize_format, to_ulaw
except ImportError:  # pragma: no cover - legacy flat import fallback
    from g711 import from_ulaw, normalize_format, to_ulaw

logger = logging.getLogger("media_bridge")


class CallMediaBridge:
    FRAME_BYTES = 160
    STARTUP_INPUT_SECONDS = 8
    LIVE_INPUT_SECONDS = 2
    STARTUP_MEDIA_SECONDS = 5.0

    def __init__(self, websocket, on_start=None, on_played=None, dialect="vobiz", prefetched=None):
        self.websocket = websocket
        # 'vobiz' (playAudio/clearAudio) or 'voicelink' (media/clear). The
        # pipelines always see 8 kHz mu-law; carrier formats convert here.
        self.dialect = dialect
        self._prefetched = list(prefetched or [])
        self.media_format = "ulaw"
        self.carrier_stopped = False
        self.custom_parameters = {}
        self.silence_frames = 0
        self.on_start = on_start
        self.on_played = on_played
        self.ready = asyncio.Event()
        self.pipeline_ready = asyncio.Event()
        # Normalize carrier packets to 20ms before counting them. A carrier
        # may send 10ms packets, and provider setup has a separate time budget.
        self.input_queue = asyncio.Queue(maxsize=self.STARTUP_INPUT_SECONDS * 50)
        self._input_remainder = bytearray()
        # Pace the carrier with a small queue. Faster-than-realtime model
        # output is held upstream and remains independently interruptible.
        self.output_queue = asyncio.Queue(maxsize=50)
        self.send_lock = asyncio.Lock()
        self.stream_id = None
        self.call_sid = None
        self.active = True
        self.epoch = 0
        self._output_remainder = bytearray()
        self._queued_until = 0.0
        self._first_output = False
        self._last_queue_warning_at = 0.0
        self.pipeline = None
        self.received_messages = 0
        self.received_audio_bytes = 0
        # Optional two-track recording of the audio actually exchanged.
        self.recorder = None

    async def send_audio(self, audio):
        if not audio or not self.active:
            return
        epoch = self.epoch
        self._output_remainder.extend(audio)
        while len(self._output_remainder) >= self.FRAME_BYTES and self.active and epoch == self.epoch:
            chunk = bytes(self._output_remainder[:self.FRAME_BYTES])
            del self._output_remainder[:self.FRAME_BYTES]
            await self.output_queue.put((epoch, time.monotonic(), chunk))

    async def flush_audio(self):
        if self._output_remainder and self.active:
            chunk = bytes(self._output_remainder)
            self._output_remainder.clear()
            await self.output_queue.put((self.epoch, time.monotonic(), chunk))

    async def clear_audio(self):
        self.epoch += 1
        self._output_remainder.clear()
        while not self.output_queue.empty():
            self.output_queue.get_nowait()
            self.output_queue.task_done()
        self._queued_until = 0.0
        if self.stream_id and self.active:
            async with self.send_lock:
                if self.active:
                    if self.dialect == "voicelink":
                        message = {"event": "clear", "stream_sid": self.stream_id, "streamSid": self.stream_id}
                    else:
                        message = {"event": "clearAudio", "streamId": self.stream_id}
                    await self.websocket.send_text(json.dumps(message))

    def is_playing(self):
        return bool(self._output_remainder) or not self.output_queue.empty() or time.monotonic() < self._queued_until

    SILENCE_ULAW = b"\xff" * FRAME_BYTES

    async def _send_voicelink_silence(self):
        """Keep VoiceLink's stream fed while the agent is not speaking.

        VoiceLink hangs up a bot that sends no audio right after the stream
        starts (seen live: cause 16 within ~1 s while TTS was still warming up).
        """
        async with self.send_lock:
            if not self.active or not self.stream_id:
                return
            wire = from_ulaw(self.SILENCE_ULAW, self.media_format)
            await asyncio.wait_for(self.websocket.send_text(json.dumps({
                "event": "media", "media": {"payload": base64.b64encode(wire).decode("ascii")},
                "stream_sid": self.stream_id, "streamSid": self.stream_id})), timeout=2.0)
            self.silence_frames += 1

    async def output_worker(self):
        await self.ready.wait()
        deadline = time.monotonic()
        while self.active:
            if self.dialect == "voicelink" and self.output_queue.empty():
                if time.monotonic() >= self._queued_until:
                    await self._send_voicelink_silence()
                await asyncio.sleep(self.FRAME_BYTES / 8000)
                continue
            epoch, queued_at, chunk = await self.output_queue.get()
            try:
                if epoch != self.epoch:
                    continue
                now = time.monotonic()
                if now - deadline > len(chunk) / 8000:
                    deadline = now
                if now < deadline:
                    await asyncio.sleep(deadline - now)
                async with self.send_lock:
                    if epoch != self.epoch or not self.active:
                        continue
                    if self.dialect == "voicelink":
                        wire = from_ulaw(chunk, self.media_format)
                        payload = {"event": "media", "media": {"payload": base64.b64encode(wire).decode("ascii")}}
                        if self.stream_id:
                            # VoiceLink's key casing differs by event; send both.
                            payload["stream_sid"] = self.stream_id
                            payload["streamSid"] = self.stream_id
                    else:
                        payload = {"event": "playAudio", "media": {"contentType": "audio/x-mulaw", "sampleRate": 8000,
                                   "payload": base64.b64encode(chunk).decode("ascii")}}
                        if self.stream_id:
                            payload["streamId"] = self.stream_id
                    await asyncio.wait_for(self.websocket.send_text(json.dumps(payload)), timeout=2.0)
                    if self.recorder:
                        self.recorder.add_agent(chunk)
                now = time.monotonic()
                if not self._first_output:
                    logger.info("media_first_frame_sent call=%s queue_ms=%.1f", self.call_sid, (now - queued_at) * 1000)
                    self._first_output = True
                if now - queued_at > 1 and now - self._last_queue_warning_at >= 0.5:
                    self._last_queue_warning_at = now
                    logger.warning("media_queue_delay call=%s delay_ms=%.1f", self.call_sid, (now - queued_at) * 1000)
                deadline = max(deadline + len(chunk) / 8000, now)
                self._queued_until = now + len(chunk) / 8000
            finally:
                self.output_queue.task_done()

    async def input_worker(self):
        await self.pipeline_ready.wait()
        logger.info("media_input_ready call=%s startup_buffer_ms=%d", self.call_sid,
                    self.input_queue.qsize() * 20)
        while self.active:
            received_at, audio, startup = await self.input_queue.get()
            try:
                budget = self.STARTUP_INPUT_SECONDS if startup else self.LIVE_INPUT_SECONDS
                if time.monotonic() - received_at > budget:
                    raise RuntimeError("Caller audio exceeded input queue budget")
                await asyncio.wait_for(self.pipeline.send_caller_audio(audio), timeout=2.0)
            finally:
                self.input_queue.task_done()

    async def reader(self):
        startup_deadline = time.monotonic() + self.STARTUP_MEDIA_SECONDS
        while self.active:
            if self._prefetched:
                # Frames the route already read to identify the call.
                message = self._prefetched.pop(0)
            elif not self.ready.is_set():
                # An accepted WebSocket is not a started carrier stream. Keep
                # one absolute deadline even if unrelated control frames arrive.
                remaining = max(0, startup_deadline - time.monotonic())
                try:
                    message = await asyncio.wait_for(self.websocket.receive(), timeout=remaining)
                except asyncio.TimeoutError as error:
                    logger.error("media_start_timeout call=%s messages=%s audio_bytes=%s",
                                 self.call_sid, self.received_messages, self.received_audio_bytes)
                    raise RuntimeError("Carrier audio stream did not start within 5 seconds") from error
            else:
                message = await self.websocket.receive()
            self.received_messages += 1
            if message.get("type") == "websocket.disconnect":
                if self.dialect == "voicelink":
                    logger.info("voicelink_socket_closed call=%s code=%s messages=%s silence_frames=%s",
                                self.call_sid, message.get("code"), self.received_messages, self.silence_frames)
                return
            audio = message.get("bytes")
            if audio:
                self.ready.set()
            elif message.get("text"):
                data = json.loads(message["text"])
                event = data.get("event") or data.get("type")
                if self.received_messages == 1:
                    # Log only the event category, never media, metadata or URLs.
                    category = event if event in ("connected", "connect", "start", "media",
                                                   "playedStream", "stop", "hangup") else "other"
                    logger.info("media_first_control call=%s event=%s", self.call_sid, category)
                if event in ("connected", "connect", "start"):
                    start = data.get("start") or {}
                    if event == "start":
                        audio_format = start.get("mediaFormat") or {}
                        logger.info("media_input_format encoding=%s rate=%s tracks=%s",
                                    audio_format.get("encoding"), audio_format.get("sampleRate"), start.get("tracks"))
                    if self.dialect == "voicelink" and event == "start":
                        audio_format = start.get("media_format") or {}
                        self.media_format = normalize_format(audio_format.get("encoding") or "ulaw",
                                                             audio_format.get("sample_rate") or 8000)
                        logger.info("voicelink_media_format format=%s", self.media_format)
                        params = start.get("custom_parameters") or {}
                        if isinstance(params, str):
                            try:
                                params = json.loads(params)
                            except ValueError:
                                params = {}
                        self.custom_parameters = params if isinstance(params, dict) else {}
                    self.stream_id = (data.get("streamId") or data.get("stream_sid") or start.get("streamId") or
                                      start.get("stream_sid") or self.stream_id)
                    self.call_sid = (data.get("call_uuid") or data.get("callSid") or data.get("callId") or
                                     start.get("callSid") or start.get("call_sid") or start.get("call_uuid") or
                                     start.get("callId") or start.get("callUUID") or self.call_sid)
                    if self.stream_id or event == "start":
                        self.ready.set()
                        if self.recorder:
                            self.recorder.start()
                    if self.on_start:
                        await self.on_start(data, self.call_sid)
                elif event == "media":
                    self.stream_id = data.get("streamId") or data.get("stream_sid") or self.stream_id
                    self.ready.set()
                    media = data.get("media")
                    payload = media.get("payload") if isinstance(media, dict) else data.get("payload")
                    if (self.dialect == "voicelink" and isinstance(media, dict)
                            and media.get("track") not in (None, "inbound")):
                        payload = None  # never feed our own echoed output to STT
                    if payload:
                        audio = base64.b64decode(payload, validate=True)
                        if self.dialect == "voicelink" and self.media_format != "ulaw":
                            audio = to_ulaw(audio, self.media_format)
                elif event == "playedStream":
                    if self.output_queue.empty():
                        self._queued_until = 0.0
                    if self.on_played:
                        await self.on_played(data)
                elif event in ("stop", "hangup"):
                    self.carrier_stopped = True
                    if self.dialect == "voicelink":
                        stop = data.get("stop") if isinstance(data.get("stop"), dict) else {}
                        # Field names only plus short reason values; never numbers or audio.
                        reason = {key: str(stop.get(key))[:60] for key in ("reason", "cause", "hangupCause", "status")
                                  if stop.get(key) is not None}
                        logger.info("voicelink_stop call=%s keys=%s reason=%s messages=%s silence_frames=%s",
                                    self.call_sid, sorted(stop), reason, self.received_messages, self.silence_frames)
                    return
                elif self.dialect == "voicelink" and event != "media":
                    logger.info("voicelink_control call=%s event=%s", self.call_sid, str(event)[:30])
            if audio:
                self.received_audio_bytes += len(audio)
                received_at = time.monotonic()
                if self.recorder:
                    self.recorder.start(received_at - len(audio) / 8000)
                    self.recorder.add_caller(audio, received_at)
                startup = not self.pipeline_ready.is_set()
                self._input_remainder.extend(audio)
                while len(self._input_remainder) >= self.FRAME_BYTES:
                    frame = bytes(self._input_remainder[:self.FRAME_BYTES])
                    del self._input_remainder[:self.FRAME_BYTES]
                    # Explicit failure is reserved for a genuine duration
                    # overflow, rather than an arbitrary carrier packet count.
                    self.input_queue.put_nowait((received_at, frame, startup))

    async def close(self):
        if self.active:
            logger.info("media_closed call=%s messages=%s audio_bytes=%s first_output=%s",
                        self.call_sid, self.received_messages, self.received_audio_bytes, self._first_output)
        self.active = False
        self.ready.set()
        self.pipeline_ready.set()

