from __future__ import annotations

from datetime import date, timedelta
import hashlib
import hmac
import os
import time

from usage_metering_service import InfraiClient, UsageEvent, summarize_customer_usage, verify_webhook_signature


def main() -> None:
    client = InfraiClient()
    temporary_name = "cutover-rehearsal"
    events = [
        UsageEvent("player-42", "asset_published"),
        UsageEvent("player-42", "live_event"),
        UsageEvent("player-42", "moderation_item"),
    ]
    summary = summarize_customer_usage(events, "player-42")
    client.configure_budget(25.0, "monthly", 20.0)
    temporary_id = ""
    try:
        # Remove a prior interrupted rehearsal before creating this run's key.
        existing = client.list_keys().get("data", {}).get("items", [])
        for key in existing:
            if key.get("name") == temporary_name and key.get("status") == "active" and key.get("key_id"):
                client.revoke_key(str(key["key_id"]))
        temporary = client.create_key(temporary_name)
        temporary_id = str(temporary.get("data", {}).get("key_id", ""))
        if not temporary_id:
            raise RuntimeError("key creation did not return data.id")
        rotated = client.rotate_key(temporary_id)
        rotated_data = rotated.get("data", {})
        temporary_id = str(
            rotated_data.get("new_key_id")
            or rotated_data.get("rotated_key_id")
            or rotated_data.get("key_id", temporary_id)
        )
    finally:
        if temporary_id:
            client.revoke_key(temporary_id)
        for attempt in range(5):
            remaining = client.list_keys().get("data", {}).get("items", [])
            active = [key for key in remaining if key.get("name") == temporary_name and key.get("status") == "active"]
            if not active:
                break
            for key in active:
                if key.get("key_id"):
                    client.revoke_key(str(key["key_id"]))
            if attempt < 4:
                time.sleep(1)
        else:
            raise RuntimeError(f"active rehearsal key remains: {temporary_name}")
    webhook_url = os.environ.get("INFRAI_WEBHOOK_URL", "").strip()
    if not webhook_url:
        raise ValueError("INFRAI_WEBHOOK_URL is required and must be publicly reachable")
    webhook_secret = "local-cutover-secret"
    webhook_id = ""
    try:
        webhook = client.register_webhook(webhook_url, webhook_secret)
        webhook_id = str(webhook.get("data", {}).get("webhook_id", ""))
        if not webhook_id:
            raise RuntimeError("webhook registration did not return data.webhook_id")
        client.webhook_deliveries(webhook_id)
        payload = b'{"event":"account.updated"}'
        signature = hmac.new(webhook_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        if not verify_webhook_signature(payload, signature, webhook_secret):
            raise RuntimeError("webhook signature check failed")
        end = date.today()
        client.usage_timeseries((end - timedelta(days=30)).isoformat(), end.isoformat())
        print({"customer_id": summary.customer_id, "billable_events": summary.billable_events, "units": summary.units})
    finally:
        if webhook_id:
            client.delete_webhook(webhook_id)


if __name__ == "__main__":
    main()
