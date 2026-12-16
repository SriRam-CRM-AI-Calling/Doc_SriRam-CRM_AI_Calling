"""VoiceLink (Elision) telephony control plane.

Only the calls this platform needs: queue an outbound call, list purchased
DIDs, and keep one WebSocket bot plus each DID's routing pointed at this
server. Media itself arrives on /api/voicelink/stream (see media_bridge).

Endpoint paths and payloads follow VoiceLink's published Python SDK
(voicelink==0.1.1). Customer numbers go as a national number plus a separate
country code: VoiceLink rejects the combined form.
"""
import asyncio
import json
import logging
import re

import aiohttp

try:
    from app.core.config import settings
except ImportError:  # pragma: no cover - legacy flat import fallback
    from config import settings

logger = logging.getLogger("voicelink_client")

BASE_URLS = {
    "uat": "https://voicelinkuat.elisiontec.com/api",
    "production": "https://app.voicelink.co.in/api",
}
BOT_NAME_PREFIX = "bsg-ai-"
# VoiceLink enum values (see voicelink.enums).
ROUTE_WEBSOCKET_BOT = 3
STATUS_ACTIVE = 1


class VoiceLinkError(RuntimeError):
    """A VoiceLink request failed. The message never contains secrets or numbers."""


def voicelink_did(number):
    """'+919484950416' / '9484950416' -> '919484950416'."""
    digits = re.sub(r"\D", "", str(number or ""))
    if len(digits) == 10:
        digits = "91" + digits
    return digits if len(digits) == 12 and digits.startswith("91") else ""


def national_number(number):
    """Return (national_number, country_code) for an Indian number."""
    digits = re.sub(r"\D", "", str(number or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return (digits, "91") if len(digits) == 10 else ("", "91")


class VoiceLinkClient:
    def __init__(self, cfg=settings):
        self.settings = cfg

    @property
    def base_url(self):
        override = str(getattr(self.settings, "VOICELINK_API_BASE_URL", "") or "").strip()
        if override:
            return override.rstrip("/")
        env = str(getattr(self.settings, "VOICELINK_ENV", "production") or "production").strip().lower()
        return BASE_URLS.get(env, BASE_URLS["production"])

    @property
    def token(self):
        return str(getattr(self.settings, "VOICELINK_API_TOKEN", "") or "").strip()

    @property
    def client_id(self):
        value = str(getattr(self.settings, "VOICELINK_CLIENT_ID", "") or "").strip().lstrip("0")
        return int(value) if value.isdigit() else None

    def configured(self):
        return bool(self.token and self.client_id)

    async def _request(self, method, path, *, params=None, body=None, retries=1, extra_headers=None):
        if not self.configured():
            raise VoiceLinkError("VoiceLink is not configured (VOICELINK_API_TOKEN / VOICELINK_CLIENT_ID).")
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        params = {k: v for k, v in (params or {}).items() if v is not None}
        timeout = aiohttp.ClientTimeout(total=15, connect=5)
        for attempt in range(retries + 1):
            try:
                async with (
                    aiohttp.ClientSession(timeout=timeout) as session,
                    session.request(
                        method,
                        self.base_url + path,
                        params=params or None,
                        json=body,
                        headers=headers,
                    ) as response,
                ):
                    text = await response.text()
                    try:
                        payload = json.loads(text) if text else None
                    except ValueError:
                        payload = None
                    if response.status in (429, 502, 503, 504) and attempt < retries:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    if response.status >= 400 or (isinstance(payload, dict) and payload.get("status") is False):
                        message = ""
                        if isinstance(payload, dict):
                            message = str(payload.get("message") or payload.get("error") or "")[:200]
                        logger.warning("voicelink_request_failed path=%s status=%s", path, response.status)
                        raise VoiceLinkError(f"VoiceLink rejected {path} (HTTP {response.status}). {message}".strip())
                    if isinstance(payload, dict) and "data" in payload:
                        return payload["data"]
                    return payload
            except (TimeoutError, aiohttp.ClientError) as error:
                if attempt < retries and method == "GET":
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise VoiceLinkError(f"VoiceLink unreachable for {path}: {type(error).__name__}") from error
        raise VoiceLinkError(f"VoiceLink request failed for {path}")

    @staticmethod
    def _rows(data):
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            rows = data.get("data")
            if isinstance(rows, list):
                return rows
        return []

    async def _all_pages(self, path, params=None):
        rows, page = [], 1
        while page <= 50:
            data = await self._request("GET", path, params={**(params or {}), "page": page, "per_page": 100})
            batch = self._rows(data)
            rows.extend(batch)
            last = data.get("last_page") if isinstance(data, dict) else None
            if not batch or not last or page >= int(last):
                break
            page += 1
        return rows

    # ----------------------------------------------------------- outbound calls
    async def add_lead(self, *, did_number, customer_number, websocket_url, webhook_url,
                       custom_parameters=None, idempotency_key=None):
        """Queue one outbound call. Mirrors vobiz_client.initiate_call's result shape."""
        national, country = national_number(customer_number)
        did = voicelink_did(did_number)
        if not national or not did:
            return {"success": False, "status": 400, "error": "Invalid caller ID or customer number.",
                    "data": {"error": "invalid_number"}, "accepted_unknown": False}
        params_payload = dict(custom_parameters or {})
        if idempotency_key:
            params_payload.setdefault("idempotency_key", idempotency_key)
        body = {
            "did_number": did,
            "customer_number": national,
            "country_code": country,
            "custom_parameters": json.dumps(params_payload),
            "websocket_url": websocket_url,
            "webhook_url": webhook_url,
        }
        # call_limit is undocumented. Sending call_limit=1 (meant as one channel)
        # made VoiceLink clear every answered call after ~1 s, so it is never
        # sent; concurrency is enforced by this platform's dialer instead.
        extra_headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        try:
            req_kwargs = {"body": body, "retries": 0}
            if extra_headers:
                req_kwargs["extra_headers"] = extra_headers
            data = await self._request("POST", "/v1/add_lead", **req_kwargs)
        except VoiceLinkError as error:
            if "unreachable" in str(error):
                # A lost response cannot prove the call was not queued.
                return {"success": False, "status": 0, "error": str(error), "accepted_unknown": True}
            # VoiceLink answered with a refusal (e.g. HTTP 402 wallet empty):
            # the call was definitely not queued, so its slot can be released.
            return {"success": False, "status": 400, "error": str(error),
                    "data": {"error": str(error)}, "accepted_unknown": False}
        data = data if isinstance(data, dict) else {}
        queue_id = data.get("outbound_queue_id") or data.get("id")
        return {"success": True, "status": 200, "data": {"outbound_queue_id": queue_id}}

    # ------------------------------------------------------------ inventory
    async def list_dids(self):
        rows = await self._all_pages("/v1/reseller/did/purchased", {"client_id": self.client_id})
        result = []
        for row in rows:
            did = voicelink_did(row.get("did_number"))
            if did:
                result.append({"did_number": did, "voicelink_id": row.get("id"),
                               "status": row.get("status"), "status_label": row.get("status_label"),
                               "type_label": row.get("type_label"), "expiry_date": row.get("expiry_date")})
        return result

    async def list_bots(self):
        return await self._all_pages("/v1/websocket-bot/list", {"client_id": self.client_id})

    async def ensure_bot(self, *, websocket_url, webhook_url, name=None, audio_format="ulaw"):
        """Create or update this platform's bot so it points at this server."""
        name = name or BOT_NAME_PREFIX + str(getattr(self.settings, "VOICELINK_ENV", "production"))
        body = {"bot_name": name, "websocket_url": websocket_url, "webhook_url": webhook_url,
                "audio_format": audio_format, "status": STATUS_ACTIVE, "noise_cancel": 0,
                "client_id": self.client_id}
        for bot in await self.list_bots():
            if bot.get("bot_name") == name and bot.get("id"):
                await self._request("POST", f"/v1/websocket-bot/update/{bot['id']}", body=body)
                return int(bot["id"])
        created = await self._request("POST", "/v1/websocket-bot/create", body=body)
        bot_id = created.get("id") if isinstance(created, dict) else None
        if not bot_id:
            for bot in await self.list_bots():
                if bot.get("bot_name") == name and bot.get("id"):
                    bot_id = bot["id"]
        if not bot_id:
            raise VoiceLinkError("VoiceLink did not return the WebSocket bot id.")
        return int(bot_id)

    async def route_did(self, did_number, bot_id):
        """Route both directions of a DID to the bot.

        Whether a number may take inbound or make outbound calls is enforced by
        this platform (owner console inventory), not by VoiceLink routing.
        """
        did = voicelink_did(did_number)
        routes = await self._all_pages("/v1/call-routing/list", {"client_id": self.client_id})
        body = {
            "for_inbound_call": ROUTE_WEBSOCKET_BOT,
            "for_outbound_call": ROUTE_WEBSOCKET_BOT,
            "inbound_websocket_bot_id": int(bot_id),
            "outbound_websocket_bot_id": int(bot_id),
            "status": STATUS_ACTIVE,
        }
        for route in routes:
            if voicelink_did(route.get("did_number")) == did and route.get("id"):
                await self._request("POST", f"/v1/call-routing/update/{route['id']}", body=body)
                return int(route["id"])
        created = await self._request("POST", "/v1/call-routing/create", body={"did_number": did, **body})
        return int(created.get("id") or 0) if isinstance(created, dict) else 0


voicelink_client = VoiceLinkClient()
