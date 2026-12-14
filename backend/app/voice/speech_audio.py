"""Incremental 8 kHz WAV decoding for Sarvam's documented streaming codec."""
import array
import struct
import sys


class WavMulawStream:
    def __init__(self, pcm_converter):
        self.convert = pcm_converter
        self.buffer = bytearray()
        self.format = None
        self.remaining = None
        self.header = True
        self.odd = b''
        self.utterance_start = False

    def begin_utterance(self):
        """Sarvam may send a WAV header only once on a reused connection."""
        self.finish()
        self.utterance_start = self.format is not None


    def feed(self, chunk):
        self.buffer.extend(chunk)
        output = bytearray()
        while self.buffer:
            if self.utterance_start:
                # A reconfiguration can start another WAV container. Otherwise
                # the existing stream continues as raw PCM in its known format.
                if len(self.buffer) < 4:
                    break
                self.header = self.buffer[:4] == b'RIFF'
                if not self.header:self.remaining = None
                self.utterance_start = False
            if self.header:
                if len(self.buffer) < 12:
                    break
                if self.buffer[:4] != b'RIFF' or self.buffer[8:12] != b'WAVE':
                    raise ValueError('Sarvam did not return the requested WAV audio.')
                offset, fmt = 12, None
                while True:
                    if len(self.buffer) < offset + 8:
                        return bytes(output)
                    tag, size = struct.unpack_from('<4sI', self.buffer, offset)
                    if tag == b'data':
                        if fmt is None:
                            raise ValueError('Streaming WAV has no format header.')
                        codec, channels, sample_rate, _, _, bits = fmt
                        if channels != 1 or sample_rate != 8000 or (codec,bits) not in ((1,16),(7,8)):
                            raise ValueError('Unsupported streaming WAV format; expected mono 8 kHz PCM16 or mu-law.')
                        self.format = codec
                        self.remaining = None if size in (0,0xffffffff) else size
                        del self.buffer[:offset+8]
                        self.header = False
                        break
                    if size > 65536 or offset > 65536:
                        raise ValueError('Streaming WAV header is too large.')
                    if len(self.buffer) < offset + 8 + size:
                        return bytes(output)
                    if tag == b'fmt ':
                        if size < 16:
                            raise ValueError('Invalid streaming WAV format header.')
                        fmt = struct.unpack_from('<HHIIHH', self.buffer, offset+8)
                    offset += 8 + size + size % 2
            size = len(self.buffer) if self.remaining is None else min(len(self.buffer),self.remaining)
            audio = bytes(self.buffer[:size])
            del self.buffer[:size]
            if self.remaining is not None:
                self.remaining -= size
            if self.format == 7:
                output.extend(audio)
            else:
                pcm = self.odd + audio
                self.odd = pcm[len(pcm)//2*2:]
                samples = array.array('H')
                samples.frombytes(pcm[:len(pcm)//2*2])
                if sys.byteorder != 'little':
                    samples.byteswap()
                output.extend(self.convert(samples))
            if self.remaining == 0:
                if self.odd:
                    raise ValueError('Streaming WAV ended with a partial PCM sample.')
                self.header = True
        return bytes(output)

    def finish(self):
        if self.odd or self.buffer or (not self.header and self.remaining not in (None,0)):
            raise ValueError('Streaming WAV ended before all audio was received.')
