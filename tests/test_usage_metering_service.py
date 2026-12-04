import hashlib
import hmac

from src.usage_metering_service import UsageEvent, summarize_customer_usage, verify_webhook_signature


def test_customer_total_counts_assets_live_events_and_moderation_only() -> None:
    events = [
        UsageEvent("player-42", "asset_published", quantity=2),
        UsageEvent("player-42", "live_event"),
        UsageEvent("player-42", "moderation_item"),
        UsageEvent("player-42", "chat_message"),
        UsageEvent("player-99", "asset_published"),
    ]

    result = summarize_customer_usage(events, "player-42")

    assert result.billable_events == 3
    assert result.units == 4


def test_webhook_signature_rejects_changed_payload() -> None:
    payload = b'{"event":"account.updated"}'
    signature = hmac.new(b"secret", payload, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(payload, signature, "secret")
    assert not verify_webhook_signature(payload + b"!", signature, "secret")
