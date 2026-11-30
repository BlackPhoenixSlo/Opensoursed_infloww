# MYM runs on one whole Shim over its web API, not its Agency API or MCP consent route

**Status: accepted** (2026-11-30, `.scratch/mym/plan.md` D-route; `.scratch/mym-relay/issues/01`; re-decided by issue 07 if the MCP consent route covers chat and revenue).

MYM has no public API, but its logged-out creator bundle shows two official routes: an Agency API (a verified agency with a signed contract, the creator's SMS consent, API keys "for its CRM tools") and an MCP consent route (scopes `chat:read` … `posts:manage`, certified creators only), and Infloww claims an official partnership. Neither route's host, auth or coverage is visible without an approved agency or a signed-in creator. We decided MYM is one whole Shim on MYM's own web API (`styx.mym.fans` `/v1` + `/v2` first, `api.mym.fans` for `/creators/me` and pushes, `/app/ajax` only where capture shows no styx equivalent) behind `service/mym_backend.py`, with the Backend module as the only seam and one route per Platform: no per-account mix of routes, and a later route that covers less refuses the rest. We chose it because it is the only route buildable from evidence the Sandbox accounts can give, and the Backend module already isolates the Relay from a Platform's transport (`service/server.py:960-966`), so the Agency API (same styx JSON with a key: only the client's headers and session change; a different shape: a replacement Shim behind the same Backend) or the MCP consent route can swap in later. The cost is web-automation ToS and ban risk: it stays on Sandbox accounts, every Fan-facing write goes through ADR-0070, and the owner reads MYM's terms before any other creator links.

ASSUMPTION: Agency API keys call the same styx API (rung 4); overturned by agency-side capture, then the replacement-Shim branch applies.

## Considered Options

- **Agency API client now.** Rejected: host, auth and scopes are unseen and access needs a verified agency and a signed contract.
- **MCP client now.** Parked: server URL, client registration and tool coverage are unseen logged out (issue 07, post-login).
- **Both routes per account.** Rejected: Capabilities are per Shim class and Lacks per Platform (`service/platforms.py`), so a mixed account has no single truth for either.
