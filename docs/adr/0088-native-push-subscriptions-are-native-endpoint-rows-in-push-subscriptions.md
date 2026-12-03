# Native push subscriptions are `native:` endpoint rows in push_subscriptions

**Status: accepted** (2026-12-01, `.scratch/ios-app/issues/02` incl. both Android amendments; contract agreed with the Android sibling).

APNs and FCM device tokens are not Web Push endpoints: no URL, no p256dh/auth keys, a different wire protocol. A reader will expect a device table and a sender of their own. We decided native push is Push transports inside the existing Web Push pipeline: a Native subscription is an ordinary `push_subscriptions` row whose `endpoint` is `native:<provider>:<topic>:<token>` (parsed with `split(":", 3)` because FCM tokens contain `:`, capped at the column's 2048) and whose `p256dh`/`auth` are empty strings, written by `PUT /push/native` through push_api's existing `_save`. `push_send._send` hands a `native:` endpoint to `service/push_native.py`, whose transports answer in Web Push statuses so `push_decide.outcome` still decides retry and prune; `push_send.usable(ep)` replaces `endpoint_allowed` wherever rows are loaded, since the host allowlist rejects `native:`. Removal is the existing `DELETE /push/subscription` and logout's cookie cleanup. No migration. We chose it because every push rule is endpoint-agnostic (measured): type and Platform filters, dedup, scope, group, prune, logout cleanup and the agency copy all apply to a native device unchanged, and iOS and Android share one seam. The costs: `endpoint` now holds a non-URL and two NOT NULL key columns hold `""`, so any new code that treats `endpoint` as a URL must go through `usable`/`parse`; once rows exist on every Deployment, moving to a separate table means a data migration.

## Considered Options

- **A device table with its own sender.** Rejected: duplicates filtering, dedup, prune and cleanup, and needs a migration.
- **Reuse `PUT /push/subscription`.** Rejected: its body requires keys and an allowlisted URL; a separate route validates provider, Topic and token on their own terms.
