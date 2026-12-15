"""Official WhatsApp Cloud API transport for one clinic sender."""

import re
from datetime import UTC, datetime
from typing import Protocol

import aiohttp

_PHONE_ID = re.compile(r"^[0-9]{5,30}$")
_TO = re.compile(r"^\+[1-9][0-9]{7,14}$")
_VERSION = re.compile(r"^v[0-9]+\.[0-9]+$")
_TEMPLATE = re.compile(r"^[a-z0-9_]{1,512}$")


class WhatsAppTransport(Protocol):
    async def send_template(self, to: str, name: str, language: str, body_values: list[str]) -> str: ...
    async def send_text(self, to: str, text: str, window_expires_at: datetime) -> str: ...


class WhatsAppSendError(RuntimeError):
    """Provider did not return a usable send receipt; retry requires operator review."""


class MetaCloudAdapter:
    def __init__(self, *, phone_number_id: str, token: str, api_version: str = "v27.0") -> None:
        if not _PHONE_ID.fullmatch(phone_number_id) or not token or not _VERSION.fullmatch(api_version):
            raise ValueError("Invalid WhatsApp sender configuration")
        self.phone_number_id = phone_number_id
        self._token = token
        self.url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"

    async def _post(self, payload: dict) -> str:
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        try:
            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(timeout=timeout) as session, session.post(
                self.url, headers=headers, json=payload, allow_redirects=False
            ) as response:
                    if response.status != 200:
                        raise WhatsAppSendError(f"WhatsApp API status {response.status}")
                    body = await response.json()
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise WhatsAppSendError("WhatsApp API request failed") from exc
        message_id = (body.get("messages") or [{}])[0].get("id")
        if not isinstance(message_id, str) or not message_id.startswith("wamid."):
            raise WhatsAppSendError("WhatsApp API receipt missing")
        return message_id

    @staticmethod
    def _recipient(to: str) -> str:
        if not _TO.fullmatch(to):
            raise ValueError("Recipient must be E.164")
        return to[1:]

    async def send_template(self, to: str, name: str, language: str, body_values: list[str]) -> str:
        if not _TEMPLATE.fullmatch(name) or not re.fullmatch(r"[a-z]{2}_[A-Z]{2}", language):
            raise ValueError("Invalid approved template mapping")
        if len(body_values) > 10 or any(not isinstance(v, str) or not v or len(v) > 1024 for v in body_values):
            raise ValueError("Invalid template variables")
        template = {"name": name, "language": {"code": language}}
        if body_values:
            template["components"] = [{"type": "body", "parameters": [{"type": "text", "text": v} for v in body_values]}]
        return await self._post({"messaging_product": "whatsapp", "to": self._recipient(to), "type": "template", "template": template})

    async def send_text(self, to: str, text: str, window_expires_at: datetime) -> str:
        if window_expires_at.tzinfo is None or window_expires_at.astimezone(UTC) <= datetime.now(UTC):
            raise ValueError("WhatsApp customer-service window expired")
        if not text or len(text) > 4096:
            raise ValueError("Invalid WhatsApp text")
        return await self._post({"messaging_product": "whatsapp", "to": self._recipient(to), "type": "text", "text": {"body": text}})


