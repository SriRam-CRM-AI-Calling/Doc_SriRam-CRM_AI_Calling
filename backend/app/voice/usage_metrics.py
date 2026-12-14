"""Durable, content-free provider usage events and per-tenant reports."""
from __future__ import annotations

import csv
import io
import json
import logging
import queue
import secrets
import threading
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path

PRICING_PATH = Path(__file__).with_name("pricing") / "provider-prices-v1.json"
_WRITE_QUEUE = queue.Queue(maxsize=8192)
_WRITER_THREAD = None
_WRITER_LOCK = threading.Lock()
_STATUS_LOCK = threading.Lock()
_WRITE_FAILURES = 0
_DROPPED_EVENTS = 0
_DROPPED_BY_TENANT = {}
logger = logging.getLogger(__name__)


def writer_status():
    with _STATUS_LOCK:
        return {"queued_events": _WRITE_QUEUE.qsize(), "write_failures": _WRITE_FAILURES,
                "dropped_events": _DROPPED_EVENTS}


def _increment_status(name, tenant_id=None):
    global _WRITE_FAILURES, _DROPPED_EVENTS
    with _STATUS_LOCK:
        if name == "write_failures":
            _WRITE_FAILURES += 1
        else:
            _DROPPED_EVENTS += 1
            if tenant_id:
                tenant_id = str(tenant_id)
                _DROPPED_BY_TENANT[tenant_id] = _DROPPED_BY_TENANT.get(tenant_id, 0) + 1


def dropped_events_for_tenants(tenant_ids, *, global_scope=False):
    with _STATUS_LOCK:
        if global_scope:
            return _DROPPED_EVENTS
        return sum(_DROPPED_BY_TENANT.get(str(tenant_id), 0) for tenant_id in tenant_ids if tenant_id)


def _task_tenant_id(task):
    try:
        if task[0] == "insert":
            return task[2].get("tenant_id")
        if task[0] == "update":
            return task[3][-1]
    except BaseException:
        return None
    return None


def _write_worker():
    while True:
        task = _WRITE_QUEUE.get()
        try:
            kind = task[0]
            if kind == "barrier":
                task[1].set()
                continue
            db_factory = task[1]
            if kind == "insert":
                payload = task[2]
                try:
                    amount, currency, version = estimate_cost(payload["provider"],
                        input_tokens=payload["input_tokens"], output_tokens=payload["output_tokens"],
                        cached_tokens=payload["cached_tokens"], audio_input_tokens=payload["audio_input_tokens"],
                        audio_output_tokens=payload["audio_output_tokens"], tts_characters=payload["tts_characters"],
                        stt_seconds=payload["stt_seconds"])
                except PricingConfigurationError:
                    logger.exception("usage_pricing_config_invalid; persisting usage as unpriced")
                    amount, currency, version = None, "USD", "invalid"
                with closing(db_factory()) as conn:
                    with conn:
                        conn.execute("""INSERT INTO call_usage_events
                            (event_id,call_id,turn_id,tenant_id,combo,provider,stage,input_tokens,output_tokens,
                             model_name,cached_tokens,audio_input_tokens,audio_output_tokens,request_count,tts_characters,
                             stt_seconds,audio_output_seconds,latency_ms,estimated_cost,currency,price_version)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (payload["event_id"], payload["call_id"], payload["turn_id"], payload["tenant_id"],
                             payload["combo"], payload["provider"], payload["stage"], payload["input_tokens"],
                             payload["output_tokens"], payload["model_name"], payload["cached_tokens"], payload["audio_input_tokens"],
                             payload["audio_output_tokens"], payload["request_count"], payload["tts_characters"],
                             payload["stt_seconds"], payload["audio_output_seconds"], payload["latency_ms"], amount, currency, version))
            elif kind == "update":
                _, _, sql, params = task
                with closing(db_factory()) as conn, conn:
                    conn.execute(sql, params)
        except BaseException:
            tenant_id = _task_tenant_id(task)
            _increment_status("write_failures", tenant_id)
            if task and task[0] in ("insert", "update"):
                _increment_status("dropped_events", tenant_id)
        finally:
            _WRITE_QUEUE.task_done()


def _ensure_writer():
    global _WRITER_THREAD
    if _WRITER_THREAD and _WRITER_THREAD.is_alive():
        return
    with _WRITER_LOCK:
        if not _WRITER_THREAD or not _WRITER_THREAD.is_alive():
            _WRITER_THREAD = threading.Thread(target=_write_worker, name="usage-metrics-writer", daemon=True)
            _WRITER_THREAD.start()


def _enqueue(task, tenant_id=None):
    try:
        _ensure_writer()
        _WRITE_QUEUE.put_nowait(task)
        return True
    except BaseException:
        _increment_status("dropped_events", tenant_id or _task_tenant_id(task))
        return False


def wait_for_usage_writes(timeout=5.0):
    """Test/maintenance barrier; never used by the call path."""
    done = threading.Event()
    if not _enqueue(("barrier", done)):
        return False
    return done.wait(max(0.0, float(timeout)))


def flush_usage_writes(timeout=10.0):
    """Wait for queued writes during graceful shutdown, never from call handling."""
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        _ensure_writer()
        done = threading.Event()
        remaining = max(0.0, deadline - time.monotonic())
        _WRITE_QUEUE.put(("barrier", done), timeout=remaining)
        return done.wait(max(0.0, deadline - time.monotonic()))
    except BaseException:
        return False


_ensure_writer()


@lru_cache(maxsize=1)
def load_prices():
    try:
        with PRICING_PATH.open(encoding="utf-8") as stream:
            prices = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PricingConfigurationError(f"Cannot load usage prices from {PRICING_PATH.name}: {type(exc).__name__}") from exc
    if not isinstance(prices, dict) or not isinstance(prices.get("version"), str) or not prices["version"].strip():
        raise PricingConfigurationError("Usage price file must contain a non-empty version.")
    if not isinstance(prices.get("currency"), str) or not isinstance(prices.get("providers"), dict):
        raise PricingConfigurationError("Usage price file must contain currency and a providers object.")
    rate_suffixes = ("usd_per_million_tokens", "per_million_tokens", "per_audio_minute", "per_audio_hour", "per_1000_characters")
    for provider, entry in prices["providers"].items():
        if not isinstance(provider, str) or not isinstance(entry, dict):
            raise PricingConfigurationError("Every provider price entry must be an object keyed by provider name.")
        for field, value in entry.items():
            if field.endswith(rate_suffixes) and value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                    raise PricingConfigurationError(f"Invalid numeric rate: {provider}.{field}.")
    return prices


class PricingConfigurationError(ValueError):
    """The versioned pricing document is unreadable or has an invalid shape."""


def estimate_cost(provider, *, input_tokens=None, output_tokens=None, cached_tokens=None,
                  audio_input_tokens=None, audio_output_tokens=None, tts_characters=0,
                  stt_seconds=0, prices=None):
    """Return (amount, currency, version); amount remains null when any billed unit is unknown."""
    prices = prices or load_prices()
    entry = prices.get("providers", {}).get(provider)
    if not entry:
        return None, prices.get("currency", "USD"), prices.get("version", "")
    currency = entry.get("currency", prices.get("currency", "USD"))
    if entry.get("usage_only"):
        return None, currency, prices.get("version", "")
    amount = 0.0
    units = []
    if input_tokens:
        cached = min(int(cached_tokens or 0), int(input_tokens))
        uncached = int(input_tokens) - cached
        cache_rate = entry.get("cached_input_" + ("per_million_tokens" if currency == "INR" else "usd_per_million_tokens"))
        input_rate = entry.get("input_" + ("per_million_tokens" if currency == "INR" else "usd_per_million_tokens"))
        if cached:
            units.append((cached, cache_rate, 1_000_000))
        if uncached:
            units.append((uncached, input_rate, 1_000_000))
    if output_tokens:
        rate = entry.get("output_" + ("per_million_tokens" if currency == "INR" else "usd_per_million_tokens"))
        units.append((int(output_tokens), rate, 1_000_000))
    if audio_input_tokens:
        units.append((int(audio_input_tokens), entry.get("audio_input_usd_per_million_tokens"), 1_000_000))
    if audio_output_tokens:
        units.append((int(audio_output_tokens), entry.get("audio_output_usd_per_million_tokens"), 1_000_000))
    if tts_characters:
        units.append((int(tts_characters), entry.get("per_1000_characters"), 1_000))
    if stt_seconds:
        if entry.get("per_audio_minute") is not None:
            units.append((float(stt_seconds), entry["per_audio_minute"], 60))
        elif entry.get("per_audio_hour") is not None:
            units.append((float(stt_seconds), entry["per_audio_hour"], 3600))
    for count, rate, denominator in units:
        if rate is None:
            return None, currency, prices.get("version", "")
        amount += count * float(rate) / denominator
    # An event with no billable units is missing usage, not proof of a free call.
    return (round(amount, 8) if units else None), currency, prices.get("version", "")


class UsageRecorder:
    """Recorder methods intentionally swallow DB/metrics errors so calls are unaffected."""
    def __init__(self, call_id, tenant_id, combo, db_factory):
        self.call_id = str(call_id)
        self.tenant_id = str(tenant_id)
        self.combo = str(combo)
        self.db_factory = db_factory
        self._audio_seconds = 0.0
        self._audio_provider = "deepgram_stt"
        self._audio_turn_id = None

    def set_call_id(self, call_id):
        try:
            if call_id:
                call_id = str(call_id)
                previous = self.call_id
                if call_id != previous:
                    _enqueue(("update", self.db_factory,
                        "UPDATE call_usage_events SET call_id=? WHERE call_id=? AND tenant_id=?",
                        (call_id, previous, self.tenant_id)), self.tenant_id)
                    self.call_id = call_id
        except BaseException:
            _increment_status("dropped_events", self.tenant_id)

    def set_combo(self, combo):
        try:
            if combo:
                combo = str(combo)
                previous = self.combo
                if combo != previous:
                    _enqueue(("update", self.db_factory,
                        "UPDATE call_usage_events SET combo=? WHERE call_id=? AND tenant_id=?",
                        (combo, self.call_id, self.tenant_id)), self.tenant_id)
                    self.combo = combo
        except BaseException:
            _increment_status("dropped_events", self.tenant_id)

    def record(self, *, provider, stage, turn_id=None, input_tokens=None, output_tokens=None,
               cached_tokens=None, audio_input_tokens=None, audio_output_tokens=None,
               request_count=0, tts_characters=0, stt_seconds=0.0,
               audio_output_seconds=0.0, latency_ms=None, model_name=None):
        try:
            if stage not in {"stt", "llm", "tts", "post_call_llm"}:
                return False
            payload = {"event_id": secrets.token_hex(16), "call_id": self.call_id,
                "turn_id": str(turn_id) if turn_id is not None else None, "tenant_id": self.tenant_id,
                "combo": self.combo, "provider": str(provider), "stage": stage,
                "model_name": str(model_name or "")[:160],
                "input_tokens": input_tokens, "output_tokens": output_tokens, "cached_tokens": cached_tokens,
                "audio_input_tokens": audio_input_tokens, "audio_output_tokens": audio_output_tokens,
                "audio_output_seconds": max(0.0, float(audio_output_seconds or 0)),
                "request_count": max(0, int(request_count or 0)),
                "tts_characters": max(0, int(tts_characters or 0)),
                "stt_seconds": max(0.0, float(stt_seconds or 0)), "latency_ms": latency_ms}
            return _enqueue(("insert", self.db_factory, payload), self.tenant_id)
        except BaseException:
            _increment_status("dropped_events", self.tenant_id)
            return False

    def add_stt_audio(self, seconds, *, provider="deepgram_stt", turn_id=None):
        try:
            if self._audio_seconds and (provider != self._audio_provider or turn_id != self._audio_turn_id):
                self.flush_stt_audio()
            if not self._audio_seconds:
                self._audio_turn_id = turn_id
            self._audio_provider = provider
            self._audio_seconds += max(0.0, float(seconds))
            if self._audio_seconds >= 1.0:
                self.flush_stt_audio()
        except BaseException:
            _increment_status("dropped_events", self.tenant_id)

    def flush_stt_audio(self, *, turn_id=None):
        try:
            seconds, self._audio_seconds = self._audio_seconds, 0.0
            recorded_turn_id = self._audio_turn_id if seconds else turn_id
            self._audio_turn_id = None
            if seconds:
                self.record(provider=self._audio_provider, stage="stt", turn_id=recorded_turn_id, stt_seconds=seconds)
        except BaseException:
            _increment_status("dropped_events", self.tenant_id)


def cleanup_expired_usage_events(db_factory, retention_days=365):
    """Delete expired metrics only; callers run this in a maintenance thread."""
    days = max(1, int(retention_days))
    with closing(db_factory()) as conn, conn:
        cursor = conn.execute("DELETE FROM call_usage_events WHERE created_at < datetime('now', ?)",
                              (f"-{days} days",))
        return max(0, int(cursor.rowcount or 0))


def _connected_minutes(conn, tenant_ids, combo):
    tenant_ids = tuple(dict.fromkeys(str(item) for item in tenant_ids if item))
    if not tenant_ids:
        return 0.0
    marks = ",".join("?" for _ in tenant_ids)
    return float(conn.execute("""SELECT COALESCE(SUM(cl.duration),0)/60.0
        FROM call_logs cl WHERE cl.user_id IN (""" + marks + """) AND COALESCE(cl.duration,0)>0
        AND COALESCE(cl.status,'') NOT IN ('failed','busy','no_answer','no-answer','canceled','cancelled')
        AND EXISTS (SELECT 1 FROM call_usage_events e WHERE e.call_id=cl.id
            AND e.tenant_id=cl.user_id AND e.combo=?)""", (*tenant_ids, combo)).fetchone()[0] or 0.0)


def summary_for_tenant(conn, tenant_id):
    return summary_for_tenants(conn, [tenant_id])


def summary_for_tenants(conn, tenant_ids):
    tenant_ids = tuple(dict.fromkeys(str(item) for item in tenant_ids if item))
    if not tenant_ids:
        return []
    marks = ",".join("?" for _ in tenant_ids)
    rows = conn.execute("""SELECT combo,provider,model_name,
        COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,
        COALESCE(SUM(cached_tokens),0) cached_tokens,COALESCE(SUM(request_count),0) requests,
        COALESCE(SUM(tts_characters),0) tts_characters,COALESCE(SUM(stt_seconds),0) stt_seconds,
        COALESCE(SUM(audio_output_seconds),0) audio_output_seconds,
        SUM(estimated_cost) estimated_cost,MAX(currency) currency,COUNT(*) events,
        SUM(CASE WHEN estimated_cost IS NULL AND (request_count>0 OR input_tokens IS NOT NULL OR output_tokens IS NOT NULL
            OR cached_tokens IS NOT NULL OR audio_input_tokens IS NOT NULL OR audio_output_tokens IS NOT NULL
            OR tts_characters>0 OR stt_seconds>0) THEN 1 ELSE 0 END) unpriced_billable_events
        FROM call_usage_events WHERE tenant_id IN (""" + marks + """) GROUP BY combo,provider,model_name ORDER BY combo,provider,model_name""",
        tenant_ids).fetchall()
    usage_only_providers = {name for name, entry in load_prices().get("providers", {}).items()
                            if entry.get("usage_only")}
    provider_cache_reporting = {"gemini": "yes (usageMetadata.cachedContentTokenCount)",
        "gemini_live": "yes when Live usage metadata includes cached-content tokens",
        "vertex_live": "yes (Live usage metadata cached-token counts)",
        "deepseek": "yes (usage.prompt_cache_hit_tokens)",
        "groq": "model-dependent (usage.prompt_tokens_details.cached_tokens)",
        "sarvam_llm": "V1 response exposes input/output usage; prompt caching is not documented for sarvam-105b-conversations. V2 session affinity caching is documented for gemma4 only.",
        "deepgram_stt": "not applicable", "sarvam_stt": "not applicable",
        "gladia_stt": "not applicable", "deepgram_tts": "not applicable",
        "sarvam_tts": "not applicable", "rumik": "not applicable", "cartesia": "not applicable",
        "gemini_live_stt": "not applicable", "vertex_live_stt": "not applicable",
        "gemini_live_tts": "not applicable", "vertex_live_tts": "not applicable"}
    by_combo = {}
    for row in rows:
        provider_item = dict(row)
        provider_item["total_tokens"] = (provider_item["input_tokens"] or 0) + (provider_item["output_tokens"] or 0)
        provider_item["cached_token_reporting"] = provider_cache_reporting.get(provider_item["provider"], "unknown")
        provider_item["usage_only"] = provider_item["provider"] in usage_only_providers
        provider_item["pricing_status"] = ("usage_only" if provider_item["usage_only"] else
            "priced" if provider_item["estimated_cost"] is not None else "unpriced")
        combo = provider_item["combo"]
        summary = by_combo.setdefault(combo, {"combo": combo, "providers": [], "input_tokens": 0,
            "output_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0, "tts_characters": 0,
            "stt_seconds": 0.0, "audio_output_seconds": 0.0, "events": 0, "estimated_cost_by_currency": {},
            "_cost_known": True, "_cacheable_input": 0, "_cache_hits": 0})
        summary["providers"].append(provider_item)
        for field in ("input_tokens", "output_tokens", "cached_tokens", "total_tokens", "requests", "tts_characters", "events"):
            summary[field] += provider_item[field] or 0
        summary["stt_seconds"] += provider_item["stt_seconds"] or 0
        summary["audio_output_seconds"] += provider_item["audio_output_seconds"] or 0
        if provider_item["cached_token_reporting"].startswith("yes"):
            summary["_cacheable_input"] += provider_item["input_tokens"] or 0
            summary["_cache_hits"] += provider_item["cached_tokens"] or 0
        if (not provider_item["usage_only"] and (provider_item["unpriced_billable_events"]
                or (provider_item["requests"] and provider_item["estimated_cost"] is None))):
            summary["_cost_known"] = False
        elif provider_item["estimated_cost"] is not None:
            currency = provider_item["currency"]
            summary["estimated_cost_by_currency"][currency] = summary["estimated_cost_by_currency"].get(currency, 0.0) + provider_item["estimated_cost"]
    result = []
    for summary in by_combo.values():
        minutes = _connected_minutes(conn, tenant_ids, summary["combo"])
        summary["connected_minutes"] = round(minutes, 4)
        summary["tokens_per_minute"] = round((summary["input_tokens"] + summary["output_tokens"]) / minutes, 2) if minutes else None
        summary["requests_per_minute"] = round(summary["requests"] / minutes, 2) if minutes else None
        summary["tts_characters_per_minute"] = round(summary["tts_characters"] / minutes, 2) if minutes else None
        summary["cache_hit_rate"] = round(summary["_cache_hits"] / summary["_cacheable_input"], 4) if summary["_cacheable_input"] else None
        summary["estimated_cost_complete"] = summary["_cost_known"]
        if summary["_cost_known"] and len(summary["estimated_cost_by_currency"]) == 1:
            currency, amount = next(iter(summary["estimated_cost_by_currency"].items()))
            summary["estimated_cost"] = round(amount, 8)
            summary["currency"] = currency
            summary["estimated_cost_status"] = "priced"
        elif summary["_cost_known"] and len(summary["estimated_cost_by_currency"]) > 1:
            summary["estimated_cost"] = "multi_currency"
            summary["currency"] = None
            summary["estimated_cost_status"] = "multi_currency"
        else:
            summary["estimated_cost"] = "unpriced"
            summary["currency"] = None
            summary["estimated_cost_status"] = "unpriced"
            summary["estimated_cost_complete"] = False
        summary["cost_per_connected_minute_by_currency"] = {
            currency: round(amount / minutes, 8) for currency, amount in summary["estimated_cost_by_currency"].items()
        } if minutes and summary["_cost_known"] else {}
        for provider_item in summary["providers"]:
            if provider_item["estimated_cost"] is None:
                provider_item["estimated_cost"] = "unpriced"
        del summary["_cost_known"], summary["_cacheable_input"], summary["_cache_hits"]
        result.append(summary)
    return result


def data_completeness_for_tenants(conn, tenant_ids, *, global_dropped=False):
    tenant_ids = tuple(dict.fromkeys(str(item) for item in tenant_ids if item))
    if tenant_ids:
        marks = ",".join("?" for _ in tenant_ids)
        unpriced_rows = conn.execute("""SELECT COUNT(*) FROM call_usage_events
            WHERE tenant_id IN (""" + marks + """) AND estimated_cost IS NULL
            AND (request_count>0 OR input_tokens IS NOT NULL OR output_tokens IS NOT NULL
                OR cached_tokens IS NOT NULL OR audio_input_tokens IS NOT NULL OR audio_output_tokens IS NOT NULL
                OR tts_characters>0 OR stt_seconds>0 OR audio_output_seconds>0)""", tenant_ids).fetchone()[0]
    else:
        unpriced_rows = 0
    return {"dropped_events": dropped_events_for_tenants(tenant_ids, global_scope=global_dropped),
            "unpriced_rows": int(unpriced_rows or 0)}


CSV_FIELDS = ("tenant_id", "combo", "provider", "model_name", "stage", "call_id", "turn_id", "input_tokens", "output_tokens",
    "cached_tokens", "audio_input_tokens", "audio_output_tokens", "request_count", "tts_characters",
    "stt_seconds", "audio_output_seconds", "latency_ms", "estimated_cost", "currency", "price_version", "created_at")


def csv_for_tenant(conn, tenant_id):
    return csv_for_tenants(conn, [tenant_id])


def csv_for_tenants(conn, tenant_ids):
    tenant_ids = tuple(dict.fromkeys(str(item) for item in tenant_ids if item))
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    if not tenant_ids:
        return output.getvalue()
    marks = ",".join("?" for _ in tenant_ids)
    rows = conn.execute("SELECT " + ",".join(CSV_FIELDS) + " FROM call_usage_events WHERE tenant_id IN (" + marks + ") ORDER BY created_at,tenant_id,call_id", tenant_ids)
    for row in rows:
        item = dict(row)
        if item["estimated_cost"] is None:
            item["estimated_cost"] = "unpriced"
        writer.writerow(item)
    return output.getvalue()


def usage_tenant_scope(conn, actor):
    """Resolve usage visibility only from the authenticated role and explicit reseller map."""
    role = str(actor.get("role", ""))
    actor_id = str(actor.get("id", ""))
    if role == "admin":
        return [row[0] for row in conn.execute(
            "SELECT DISTINCT tenant_id FROM call_usage_events ORDER BY tenant_id").fetchall()]
    if role == "reseller":
        return [row[0] for row in conn.execute(
            "SELECT customer_id FROM usage_reseller_customers WHERE reseller_id=? ORDER BY customer_id",
            (actor_id,)).fetchall()]
    return [actor_id] if actor_id else []
