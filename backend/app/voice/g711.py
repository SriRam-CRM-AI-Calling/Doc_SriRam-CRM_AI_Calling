"""Dependency-free G.711 helpers for carrier media.

Every voice pipeline in this project reads and writes 8 kHz mu-law. Some
carriers (VoiceLink) may stream A-law or linear PCM instead, whatever the bot
was configured for, so the media bridge converts at the edge with these
lookup tables. No resampling library is needed on the hot path.
"""
from array import array
import sys

_BIAS = 0x84


def _ulaw_decode(byte):
    byte = ~byte & 0xFF
    sign = byte & 0x80
    exponent = (byte >> 4) & 0x07
    mantissa = byte & 0x0F
    sample = (((mantissa << 3) + _BIAS) << exponent) - _BIAS
    return -sample if sign else sample


def _alaw_decode(byte):
    byte ^= 0x55
    sign = byte & 0x80
    exponent = (byte >> 4) & 0x07
    mantissa = byte & 0x0F
    if exponent == 0:
        sample = (mantissa << 4) + 8
    else:
        sample = ((mantissa << 4) + 0x108) << (exponent - 1)
    return sample if sign else -sample


_SEG_UEND = (0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF)
_SEG_AEND = (0x1F, 0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF)


def _segment(value, table):
    for index, limit in enumerate(table):
        if value <= limit:
            return index
    return len(table)


def linear_to_ulaw(sample):
    """Encode one signed 16-bit sample (same output as CPython's audioop)."""
    value = sample >> 2
    if value < 0:
        value, mask = -value, 0x7F
    else:
        mask = 0xFF
    value = min(value, 8159) + (_BIAS >> 2)
    segment = _segment(value, _SEG_UEND)
    if segment >= 8:
        return 0x7F ^ mask
    return ((segment << 4) | ((value >> (segment + 1)) & 0x0F)) ^ mask


def linear_to_alaw(sample):
    """Encode one signed 16-bit sample (same output as CPython's audioop)."""
    value = sample >> 3
    if value >= 0:
        mask = 0xD5
    else:
        mask = 0x55
        value = -value - 1
    segment = _segment(value, _SEG_AEND)
    if segment >= 8:
        return 0x7F ^ mask
    shift = 1 if segment < 2 else segment
    return ((segment << 4) | ((value >> shift) & 0x0F)) ^ mask


ULAW_TO_LINEAR = tuple(_ulaw_decode(i) for i in range(256))
ALAW_TO_LINEAR = tuple(_alaw_decode(i) for i in range(256))
ULAW_TO_ALAW = bytes(linear_to_alaw(ULAW_TO_LINEAR[i]) for i in range(256))
ALAW_TO_ULAW = bytes(linear_to_ulaw(ALAW_TO_LINEAR[i]) for i in range(256))


def _pcm16(samples):
    data = array('h', samples)
    if sys.byteorder != 'little':
        data.byteswap()
    return data.tobytes()


def _samples(pcm):
    pcm = pcm[:len(pcm) - (len(pcm) % 2)]
    data = array('h')
    data.frombytes(pcm)
    if sys.byteorder != 'little':
        data.byteswap()
    return data


def normalize_format(encoding, sample_rate):
    """Map a carrier media_format to one of: ulaw, alaw, l16, l16_16k."""
    name = str(encoding or '').strip().lower()
    if name.startswith('audio/'):
        name = name[6:]
    name = name.replace('x-', '').replace('-', '').replace('_', '')
    try:
        rate = int(sample_rate or 8000)
    except (TypeError, ValueError):
        rate = 8000
    if name in ('ulaw', 'mulaw', 'pcmu', 'g711ulaw'):
        return 'ulaw'
    if name in ('alaw', 'pcma', 'g711alaw'):
        return 'alaw'
    if name in ('l16', 'linear16', 'pcm', 'l1616k', 'slin', 'slin16'):
        return 'l16_16k' if rate == 16000 or name.endswith('16k') or name == 'slin16' else 'l16'
    raise ValueError('Unsupported carrier audio format')


def to_ulaw(audio, fmt):
    """Convert carrier audio in ``fmt`` to 8 kHz mu-law."""
    if fmt == 'ulaw':
        return audio
    if fmt == 'alaw':
        return audio.translate(ALAW_TO_ULAW)
    samples = _samples(audio)
    if fmt == 'l16_16k':
        # Average pairs: a simple low-pass before halving the rate.
        samples = [(samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)]
    return bytes(linear_to_ulaw(s) for s in samples)


def from_ulaw(audio, fmt):
    """Convert 8 kHz mu-law pipeline audio to the carrier's ``fmt``."""
    if fmt == 'ulaw':
        return audio
    if fmt == 'alaw':
        return audio.translate(ULAW_TO_ALAW)
    samples = [ULAW_TO_LINEAR[b] for b in audio]
    if fmt == 'l16_16k':
        doubled = []
        for index, sample in enumerate(samples):
            following = samples[index + 1] if index + 1 < len(samples) else sample
            doubled.extend((sample, (sample + following) // 2))
        samples = doubled
    return _pcm16(samples)


def bytes_per_ulaw_byte(fmt):
    """Carrier bytes produced for each 8 kHz mu-law byte."""
    return {'ulaw': 1, 'alaw': 1, 'l16': 2, 'l16_16k': 4}[fmt]
