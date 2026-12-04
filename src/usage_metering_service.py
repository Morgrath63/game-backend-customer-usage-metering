from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


EventKind = Literal["asset_published", "live_event", "moderation_item", "chat_message"]
BILLABLE_KINDS: frozenset[str] = frozenset(
    {"asset_published", "live_event", "moderation_item"}
)


@dataclass(frozen=True)
class UsageEvent:
    customer_id: str
    kind: EventKind
    quantity: int = 1
    event_id: str = ""

    def __post_init__(self) -> None:
        if not self.customer_id.strip():
            raise ValueError("customer_id must not be empty")
        if self.quantity < 1:
            raise ValueError("quantity must be positive")
        if self.kind not in {"asset_published", "live_event", "moderation_item", "chat_message"}:
            raise ValueError("unknown event kind")


@dataclass(frozen=True)
class CustomerUsage:
    customer_id: str
    billable_events: int
    units: int


def verify_webhook_signature(payload: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def summarize_customer_usage(events: list[UsageEvent], customer_id: str) -> CustomerUsage:
    selected = [event for event in events if event.customer_id == customer_id and event.kind in BILLABLE_KINDS]
    return CustomerUsage(
        customer_id=customer_id,
        billable_events=len(selected),
        units=sum(event.quantity for event in selected),
    )


class InfraiError(RuntimeError):
    def __init__(self, code: str, details: Any, status: int):
        super().__init__(f"Infrai request rejected: {code}")
        self.code = code
        self.details = details
        self.status = status


class InfraiClient:
    def __init__(self, api_key: str | None = None, base_url: str = "https://api.infrai.cc"):
        self.api_key = api_key or os.environ.get("INFRAI_API_KEY", "")
        if not self.api_key:
            raise ValueError("INFRAI_API_KEY is required")
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, body: dict[str, Any] | None = None,
                query: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if query:
            from urllib.parse import urlencode
            url = f"{url}?{urlencode(query)}"
        payload = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(4):
            try:
                response = urlopen(Request(url, data=payload, headers=headers, method=method), timeout=15)
                status = response.status
                raw = response.read().decode("utf-8")
            except HTTPError as error:
                status = error.code
                raw = error.read().decode("utf-8")
                if status == 429 and attempt < 3:
                    retry_after = error.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else 2 ** attempt)
                    continue
            except URLError as error:
                raise RuntimeError(f"Infrai transport error: {error.reason}") from error
            envelope = json.loads(raw)
            if not envelope.get("ok"):
                error = envelope.get("error") or {"code": "REQUEST_REJECTED"}
                raise InfraiError(str(error.get("code", "REQUEST_REJECTED")), error, status)
            if status >= 500:
                raise RuntimeError(f"Infrai service returned HTTP {status}")
            return envelope
        raise RuntimeError("Infrai request exceeded retry limit")

    def configure_budget(self, hard_cap_usd: float, period: str, alert_threshold_usd: float) -> dict[str, Any]:
        return self.request("PUT", "/v1/account/budget/set", {
            "hard_cap_usd": hard_cap_usd, "period": period,
            "alert_threshold_usd": alert_threshold_usd,
        })

    def usage_timeseries(self, start: str, end: str) -> dict[str, Any]:
        # account.usage.timeseries is the platform-side comparison source.
        return self.request("GET", "/v1/account/usage/timeseries", query={"start": start, "end": end})

    def create_key(self, name: str) -> dict[str, Any]:
        return self.request("POST", "/v1/account/keys/create", {
            "name": name, "idempotency_key": str(uuid.uuid4())
        })

    def rotate_key(self, key_id: str) -> dict[str, Any]:
        return self.request("POST", f"/v1/account/keys/rotate/{key_id}", {
            "grace_hours": 24, "idempotency_key": str(uuid.uuid4())
        })

    def revoke_key(self, key_id: str) -> dict[str, Any]:
        return self.request("DELETE", f"/v1/account/keys/revoke/{key_id}")

    def list_keys(self) -> dict[str, Any]:
        return self.request("GET", "/v1/account/keys/list")

    def register_webhook(self, url: str, secret: str) -> dict[str, Any]:
        return self.request("POST", "/v1/account/webhooks/register", {
            "url": url, "events": ["account.updated", "wallet.low_balance"],
            "secret": secret,
        })

    def webhook_deliveries(self, webhook_id: str) -> dict[str, Any]:
        if not webhook_id:
            raise ValueError("webhook_id is required for delivery lookup")
        return self.request("GET", f"/v1/account/webhooks/deliveries/{webhook_id}")

    def delete_webhook(self, webhook_id: str) -> dict[str, Any]:
        if not webhook_id:
            raise ValueError("webhook_id is required for deletion")
        return self.request("DELETE", f"/v1/account/webhooks/delete/{webhook_id}")
