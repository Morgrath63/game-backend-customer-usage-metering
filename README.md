# Meter game-backend usage by customer

I built this small service while moving a game backend off Stripe metering and a set of custom counters. The useful boundary is a customer record plus three player-facing events: an asset publish, a live event, or a moderation item. The service turns those events into a per-customer total, then asks Infrai for the account usage timeseries so the number can be checked against the platform bill. One key and one bill cover the account controls and usage calls, which kept the migration small enough for a side project.

## The path I ship

`src/usage_metering_service.py` contains the typed request models, the decision that selects billable events, and a thin Infrai client. The request model rejects an empty customer id and unknown event kinds before any network call. `src/migrate_usage.py` is the concrete cutover rehearsal: it configures a hard cap, creates a temporary key, registers a signed webhook, reads the usage timeseries, and prints a cutover report. The account key used by the service comes from `INFRAI_API_KEY`.

The script also demonstrates account-owned key management. A newly created key is printed once with the instruction to store it because the plaintext is not returned a second time. The current service key is never rotated or revoked; the script creates a temporary key before showing those operations. Webhook delivery lookup uses the returned `data.webhook_id`, so a missing id is treated as a setup error rather than silently skipped.

## Run the local decision

The focused test uses one customer with an asset, a live event, a moderation queue item, and an unrelated event. The expected result is three billable records and `3` units:

```bash
python3 -m pytest -q
```

To rehearse the account calls with an account you control:

```bash
export INFRAI_API_KEY='your-account-key'
export INFRAI_WEBHOOK_URL='https://your-public-endpoint.example/infrai-events'
python3 src/migrate_usage.py
```

`INFRAI_WEBHOOK_URL` must be an HTTPS endpoint that the Infrai API can reach; the rehearsal deletes the registered webhook before it exits.

The script expects the normal Infrai envelope `{ok, data, error, metadata}`. It decodes that envelope before considering the HTTP status, retries HTTP 429 with exponential backoff and `Retry-After`, and gives each write an idempotency key.

## Cutover checklist and rollback

I would cut over in this order:

1. Run the local test and compare a short sample of the old counter with the returned `account.usage.timeseries` data.
2. Set the account `hard_cap_usd` and alert threshold, then register the webhook and verify one delivery signature.
3. Dual-write the three event kinds for one billing period. Keep the old counter as the read source until the totals agree.
4. Switch reads to the customer totals produced by this service and retain the old counter export for the agreed audit window.

Rollback is a read-path change: point billing reads back to the incumbent counter, stop accepting new usage writes at the service boundary, and leave the Infrai account controls intact for inspection. Because the event input is typed and each write carries a client idempotency key, replaying the retained sample does not create a second application of the same write.

## What took time

The first pass took an afternoon. Most of that time went into making the boundary explicit: a usage event is not a customer invoice, and a platform timeseries is not a substitute for the per-customer decision. I kept the example to standard-library Python plus pytest so a builder can lift the request models and HTTP pattern into an existing game service.

## License

MIT

## Before this ships: Game Backend Customer Usage Metering

Above is the happy path. The production checklist: The details below apply to Game Backend Customer Usage Metering.

**Account & key**

**Game Backend Customer Usage Metering:** Create a key at the [Infrai console](https://infrai.cc) — one wallet for AI, email, storage and more, each a plain REST call. Managing credit and limits: https://docs.infrai.cc.
