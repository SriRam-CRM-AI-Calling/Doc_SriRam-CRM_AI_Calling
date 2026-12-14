"""Private, bounded audio cache. Cache failures never fail a conversation.

RAM remains on the immediate playback path. Disk survives restart; optional
Redis/R2 tiers share matching audio when approved services are configured.
Nothing here is a call queue, wallet, provider quota or conversation cache.
"""
import asyncio
import hashlib
import logging
import os
import struct
import tempfile
import time
from pathlib import Path

log = logging.getLogger('greeting_cache')
MAX_AUDIO = 1024 * 1024
HEADER = b'BSGA1'


def pack(audio, now):
    return HEADER + struct.pack('>d', now) + hashlib.sha256(audio).digest() + audio


def unpack(value, ttl, now):
    if not isinstance(value, bytes) or not value.startswith(HEADER) or not 45 < len(value) <= MAX_AUDIO + 45:
        return None
    created = struct.unpack('>d', value[5:13])[0]
    audio = value[45:]
    if created > now + 60 or now - created > ttl or hashlib.sha256(audio).digest() != value[13:45]:
        return None
    return audio


class GreetingCache:
    def __init__(self, directory, *, ttl=7 * 86400, max_files=512, redis_client=None, object_client=None, bucket=''):
        self.directory = Path(directory).resolve()
        self.ttl = max(1, int(ttl))
        self.max_files = max(1, int(max_files))
        self.redis = redis_client
        self.objects = object_client
        self.bucket = bucket
        self.stats = {'hits': 0, 'misses': 0, 'writes': 0, 'errors': 0}
        self.pending = set()

    @staticmethod
    def digest(key):
        return hashlib.sha256(key.encode()).hexdigest()

    def _read(self, name):
        path = self.directory / (name + '.audio')
        if not path.exists() or path.stat().st_size > MAX_AUDIO + 45:
            return None
        with path.open('rb') as handle:
            return handle.read(MAX_AUDIO + 46)

    def _write(self, name, value):
        self.directory.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=self.directory, prefix='write-', suffix='.tmp')
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(value)
            os.replace(temporary, self.directory / (name + '.audio'))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        # Only our content-addressed artifacts, never arbitrary application files.
        files = sorted(self.directory.glob('*.audio'), key=lambda p: p.stat().st_mtime)
        for old in files[:-self.max_files]:
            old.unlink(missing_ok=True)

    def _object_read(self, name):
        result = self.objects.get_object(Bucket=self.bucket, Key='greetings/v1/' + name)
        body = result['Body']
        try:
            if int(result.get('ContentLength', 0)) > MAX_AUDIO + 45:
                return None
            return body.read(MAX_AUDIO + 46)
        finally:
            body.close()

    async def get(self, key):
        name, value = self.digest(key), None
        try:
            # Prefer local disk to avoid adding network delay to phone playback.
            value = await asyncio.to_thread(self._read, name)
            audio = unpack(value, self.ttl, time.time())
            if not audio and self.redis:
                value = await asyncio.wait_for(self.redis.get('bsg:greeting:v1:' + name), .2)
                audio = unpack(value, self.ttl, time.time())
            if not audio and self.objects:
                value = await asyncio.wait_for(asyncio.to_thread(self._object_read, name), .4)
                audio = unpack(value, self.ttl, time.time())
            if audio:
                self.stats['hits'] += 1
                return audio
        except Exception:
            self.stats['errors'] += 1
            log.warning('greeting_cache_read_failed')
        self.stats['misses'] += 1
        return None

    async def put(self, key, audio):
        if not audio or len(audio) > MAX_AUDIO:
            return
        name, value = self.digest(key), pack(audio, time.time())
        try:
            await asyncio.to_thread(self._write, name, value)
            self.stats['writes'] += 1
        except Exception:
            self.stats['errors'] += 1
            log.warning('greeting_cache_write_failed')
        if self.redis:
            try:
                await asyncio.wait_for(self.redis.set('bsg:greeting:v1:' + name, value, ex=self.ttl), .3)
            except Exception:
                self.stats['errors'] += 1
        if self.objects:
            try:
                await asyncio.to_thread(self.objects.put_object, Bucket=self.bucket,
                    Key='greetings/v1/' + name, Body=value, ContentType='application/octet-stream')
            except Exception:
                self.stats['errors'] += 1

    def schedule_write(self, key, audio):
        # Optional persistence never delays flush/playback of the synthesized audio.
        if len(self.pending) >= 32:
            self.stats['errors'] += 1
            return
        task = asyncio.create_task(self.put(key, audio))
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

    async def close(self):
        if self.pending:
            try:
                await asyncio.wait_for(asyncio.gather(*list(self.pending), return_exceptions=True), 3)
            except asyncio.TimeoutError:
                pass
        if self.redis:
            await self.redis.aclose()


_store = None


def configured_cache(settings):
    global _store
    if not getattr(settings, 'GREETING_CACHE_ENABLED', False):
        return None
    if _store is None:
        redis_client, objects, bucket = None, None, ''
        try:
            if getattr(settings, 'GREETING_REDIS_URL', ''):
                import redis.asyncio as redis
                redis_client = redis.from_url(settings.GREETING_REDIS_URL, decode_responses=False,
                    socket_timeout=.3, socket_connect_timeout=.3, max_connections=8, protocol=2)
            if getattr(settings, 'R2_GREETING_BUCKET', ''):
                import boto3
                from botocore.config import Config
                if not all((settings.R2_ACCOUNT_ID, settings.R2_ACCESS_KEY_ID, settings.R2_SECRET_ACCESS_KEY)):
                    raise ValueError('Incomplete object storage configuration')
                bucket = settings.R2_GREETING_BUCKET
                objects = boto3.client('s3', endpoint_url=f'https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com',
                    aws_access_key_id=settings.R2_ACCESS_KEY_ID, aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
                    region_name='auto', config=Config(connect_timeout=.5, read_timeout=.5,
                                                     retries={'max_attempts': 0}))
        except Exception:
            log.warning('optional_greeting_cache_configuration_failed')
        directory = getattr(settings, 'GREETING_CACHE_DIR', '') or str(Path(__file__).parent / 'data' / 'greeting_cache')
        _store = GreetingCache(directory, ttl=getattr(settings, 'GREETING_CACHE_TTL_SECONDS', 604800),
            max_files=getattr(settings, 'GREETING_CACHE_MAX_FILES', 512), redis_client=redis_client,
            object_client=objects, bucket=bucket)
    return _store


async def cached_audio(settings, key):
    store = configured_cache(settings)
    if not store:
        return None
    try:
        return await asyncio.wait_for(store.get(key), .6)
    except asyncio.TimeoutError:
        return None


def persist_audio(settings, key, audio):
    store = configured_cache(settings)
    if store:
        store.schedule_write(key, audio)


async def close_cache():
    global _store
    if _store:
        await _store.close()
        _store = None
