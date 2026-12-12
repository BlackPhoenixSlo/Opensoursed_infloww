# Repository review guidance

Root `REVIEW.md` is canonical (mirror: `.claude/REVIEW.md` — update both together). Dev rules live in `CLAUDE.md`.

## Evidence and severity

- Each finding needs severity, file:line, a reachable failure path or concrete structural consequence, impact, and fix. Label claims measured/inferred/guess per global `~/.claude/CLAUDE.md`; guesses need investigation before becoming blockers.
- Prioritize data loss, unauthorized access, unintended fan sends/charges, false success, and unbounded external calls. Distinguish introduced defects from pre-existing problems; keep unrelated cleanup out of the fix loop.
- Review coupled state against the reducer rule in `CLAUDE.md`. Prefer simpler existing abstractions; justify structural findings with concrete consequences, not cosmetic preferences.
- Do not duplicate formatter/linter output or demand tests that merely mirror implementation. Check claims in UI copy, docs, logs, and return values against actual behavior.

## Risk checks (apply only to touched behavior)

- Account/agency boundaries: trace ownership and authorization through routes, jobs, caches, and DB queries. An `/admin/` prefix alone is not authorization.
- Fan sends: trace intended recipient, price, deduplication, retry behavior, and outbound bookkeeping. No retry may silently duplicate an external send.
- Vault carriers: creation intent must survive failures; cleanup and reconciliation must handle interrupted runs so temporary posts cannot publish unexpectedly.
- Imports and mirrors: inspect partial writes, append/close races, restart recovery, and preservation of locally edited metadata. A partial sync must not delete unseen records.
- External calls: verify bounded pagination/retries, rate limits, and coalescing. Check refresh/remount paths for repeated calls and cross-account cache contamination.
- Success states: verify the requested write actually happened; exceptions, dropped work, and no-op paths must not masquerade as success.

## Verification

- Select checks by changed behavior. Slop follows `CLAUDE.md` (quick-only, owner 2026-12-03); missing slop is never a finding. When a quick slop run was done, cite the evidence folder.
- Evidence must match the PR head (no untested code changes after it).
- Proof per global `~/.claude/CLAUDE.md` (real local path; UI settled screenshot + side-effect check); bug fixes must show the check fails without the fix and passes with it.
- Use local/dev data and stub external effects; never validate against prod or paid services (per global `~/.claude/CLAUDE.md`), and retain the repo's production approval guards.
