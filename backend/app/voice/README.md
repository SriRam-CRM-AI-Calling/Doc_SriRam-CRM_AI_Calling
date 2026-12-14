# Reused voice files

These files were copied verbatim from the read-only source repository at backend/<filename>. They are isolated under app.voice and are not imported by the M0 API or worker. They are not ready to run in this app until M6.

| File | Source role | Old imports or runtime dependencies that need replacement/verification |
|---|---|---|
| voicelink_client.py | VoiceLink REST call setup | config.settings; aiohttp |
| media_bridge.py | VoiceLink WebSocket media framing | g711 |
| g711.py | A-law, mu-law and linear PCM conversion | Python standard library |
| speech_audio.py | Audio sample conversion helpers | Python standard library |
| gemini_live_pipeline.py | Gemini Live voice session | google.genai; config.settings; indic_speech.caller_wants_end; loan/business branches must be removed in M6 |
| gemini_transport.py | Gemini Live transport helpers | Python standard library imports at module load; provider SDK/runtime assumptions need review |
| call_admission.py | Call concurrency/admission bookkeeping | tenant_platform and the old database/session model |
| call_recording.py | Audio recording/mixing | g711; local filesystem and ffmpeg availability |
| call_artifacts.py | Transcript and call artifact persistence | database.get_db and the old SQLite model |
| greeting_cache.py | Generated greeting audio cache | local filesystem; verify safe storage and cache lifetime |
| security.py | Legacy API perimeter, browser session and Vobiz callback helpers | FastAPI; old BSG cookie and VOBIZ_WEBHOOK_SECRET naming; this file does not implement Fernet encryption |
| call_outcomes.py | End-of-call outcomes and callbacks | config.settings; database.get_db; callback_worker; lead_context; aiohttp |
| usage_metrics.py | Usage and cost metrics | old database/model assumptions and local file export paths |

The source repo also contains dependencies that were intentionally not copied, including config.py, database.py, tenant_platform.py, indic_speech.py and callback_worker.py. Do not add compatibility shims in M0. M6 must adapt persistence to async SQLAlchemy/Postgres and use VoiceLink authentication, not the copied Vobiz helper.

## Provenance check

After copying, compare SHA-256 hashes with the source checkout. Only the legacy test receives a module-level pytest skip wrapper; its original test body remains preserved.
