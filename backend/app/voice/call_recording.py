"""Two-track call recording built from the media we actually exchange.

Some carriers (VoiceLink) record only part of a bot call. The media bridge
already sees the caller's audio and the agent's paced audio, so it records both
tracks on one timeline and this module mixes them into a single MP3.
"""
import array
import io
import logging
import os
import shutil
import subprocess
import tempfile
import time
import wave

from g711 import ULAW_TO_LINEAR

logger = logging.getLogger("call_recording")

SAMPLE_RATE = 8000
ULAW_SILENCE = 0xFF
MAX_SECONDS = 30 * 60


class CallRecorder:
    """Caller and agent mu-law tracks, aligned to the stream's start time."""

    def __init__(self, max_seconds=MAX_SECONDS):
        self.max_bytes = int(max_seconds * SAMPLE_RATE)
        self.started_at = None
        self.caller = bytearray()
        self.agent = bytearray()

    def start(self, now=None):
        if self.started_at is None:
            self.started_at = time.monotonic() if now is None else now

    def _offset(self, now):
        return max(0, int(((time.monotonic() if now is None else now) - self.started_at) * SAMPLE_RATE))

    def add_caller(self, ulaw, now=None):
        """Caller frames arrive in real time; pad a network gap with silence."""
        if not ulaw or self.started_at is None or len(self.caller) >= self.max_bytes:
            return
        offset = self._offset(now) - len(ulaw)
        # Small jitter is normal; only a real gap (over 200 ms) is filled.
        if offset - len(self.caller) > SAMPLE_RATE // 5:
            self.caller.extend(bytes([ULAW_SILENCE]) * (offset - len(self.caller)))
        self.caller.extend(ulaw[:self.max_bytes - len(self.caller)])

    def add_agent(self, ulaw, now=None):
        """Agent frames are recorded when sent; the sender paces them in real time."""
        if not ulaw or self.started_at is None or len(self.agent) >= self.max_bytes:
            return
        offset = min(self._offset(now), self.max_bytes)
        if offset > len(self.agent):
            self.agent.extend(bytes([ULAW_SILENCE]) * (offset - len(self.agent)))
        self.agent.extend(ulaw[:self.max_bytes - len(self.agent)])

    @property
    def has_audio(self):
        return bool(self.caller or self.agent)


def _mix_pcm(caller, agent):
    length = max(len(caller), len(agent))
    mixed = array.array("h", bytes(2 * length))
    for index in range(length):
        value = (ULAW_TO_LINEAR[caller[index]] if index < len(caller) else 0) + \
                (ULAW_TO_LINEAR[agent[index]] if index < len(agent) else 0)
        mixed[index] = 32767 if value > 32767 else (-32768 if value < -32768 else value)
    return mixed


def _wav(caller, agent):
    mixed = _mix_pcm(caller, agent)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(mixed.tobytes())
    return output.getvalue()


def _ffmpeg_mp3(caller, agent):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    with tempfile.TemporaryDirectory(prefix="callrec-") as folder:
        caller_path = os.path.join(folder, "caller.ul")
        agent_path = os.path.join(folder, "agent.ul")
        output_path = os.path.join(folder, "call.mp3")
        # An empty track still needs one sample for ffmpeg to open it.
        with open(caller_path, "wb") as handle:
            handle.write(bytes(caller) or bytes([ULAW_SILENCE]))
        with open(agent_path, "wb") as handle:
            handle.write(bytes(agent) or bytes([ULAW_SILENCE]))
        inputs = ["-f", "mulaw", "-ar", "8000", "-ac", "1", "-i", caller_path,
                  "-f", "mulaw", "-ar", "8000", "-ac", "1", "-i", agent_path]
        # normalize=0 keeps both voices at full level (ffmpeg >= 5); older
        # builds halve each input, so restore the level with volume=2.
        for mix in ("amix=inputs=2:duration=longest:normalize=0",
                    "amix=inputs=2:duration=longest,volume=2"):
            command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs,
                       "-filter_complex", mix, "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "32k", output_path]
            try:
                result = subprocess.run(command, capture_output=True, timeout=120)
            except (OSError, subprocess.SubprocessError):
                return None
            if result.returncode == 0 and os.path.getsize(output_path) > 0:
                with open(output_path, "rb") as handle:
                    return handle.read()
    return None


def render_recording(recorder):
    """Mixed MP3 (WAV if ffmpeg is unavailable), or None when nothing was recorded."""
    if not recorder or not recorder.has_audio:
        return None
    caller, agent = bytes(recorder.caller), bytes(recorder.agent)
    audio = _ffmpeg_mp3(caller, agent)
    if audio:
        return audio
    logger.warning("call_recording_ffmpeg_unavailable; saving WAV")
    return _wav(caller, agent)
