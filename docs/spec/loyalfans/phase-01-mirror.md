# Phase 01 — LoyalFans Manager mirror (Mirror recipe steps 0–6)

**Objective.** An agency sees a scrubbed, themed copy of the LoyalFans creator UI under `/loyalfans-manager/*`, made from one audited capture that wrote nothing to LoyalFans.

## Problem Statement
On LoyalFans nearly every read is a POST (435 of 539 call sites, measured in the bundle), and some writes are GETs. Today's Capture gate halts on the first inbox read, and would let a "mark read" GET through if it were not already refused by name. A blanket "let POSTs pass" would send, follow, tip or delete on a live account. The capture also holds the creator's name, fans, messages, money, a bearer token and upload keys.

## Solution
Tracer sessions stop at each unknown POST; the coordinator judges that one call and lists it by exact host and path only if it is a read. Once a session runs without a halt, one full capture follows. A generator copied from the Fansly one scrubs it, a Leak guard refuses anything live, and the app frames it for the picked Creator behind a flag that ships on.

## User Stories
1. As the coordinator, I want the rig to mask the bearer, the `NEXOSESSION` cookie, the upload keys and the socket address in everything it prints, so that no agent log holds a live credential. (pre-login)
2. As the coordinator, I want a broken page save, a landing on the login page or a failed asset to refuse the capture, so that a bad capture never looks complete. (pre-login)
3. As the owner, I want a POST to pass the gate only if its exact host and path is on that site's own list, empty until proved, so that nothing unknown leaves. (pre-login: mechanism; post-login: the entries)
4. As the owner, I want one sitting to serve Mirror and Relay, so that I sign in once. (post-login)
5. As the coordinator, I want both accounts proved by `auth/user/me` before any capture, so that no wrong account is recorded; only the role prints. (post-login)
6. As the coordinator, I want an unread sandbox chat to be still unread, for both sides, after a capture session, so that harmless is proved and not assumed. (post-login)
7. As the coordinator, I want every menu entry and checklist state in the Mirror plan as a required row, so that the capture is judged against the whole creator UI. (post-login)
8. As the coordinator, I want one audited full capture with a complete manifest, so that later steps never return for missing pages. (post-login)
9. As the owner, I want a Leak guard that fails on any identity, message, money, id, credential, script or live host, and tests itself on a planted page each run, so that nothing private ships. (pre-login)
10. As the coordinator, I want the generator to publish one page per captured row in one swap or refuse, so that a half mirror never replaces a whole one. (post-login)
11. As an agency, I want `loyalfans_manager` on by default and reading off while the build has no LoyalFans mirror, so that no empty frame shows. (pre-login)
12. As an agency user, I want `/loyalfans-manager/<page>` to open that page, an unknown one to 404, and the bare address to open the first page I may see. (pre-login: pure route function on fixtures; nav rows post-login)
13. As an agency user, I want the picked Creator's name, handle, avatar and cover in the frame, the app's theme from the first paint, and LoyalFans' own menu hidden. (post-login)
14. As an agency user, I want menus, dialogs (the Media Cloud included) and tabs to open and close as on LoyalFans, so that the copy feels real. (post-login)
15. As the owner, I want every control listed as wired, disabled by the platform, or not yet with a reason, so that no dead control is found a month later. (post-login)
16. As the owner, I want desktop and phone, light and dark screenshots from the running app, so that I can see it works. (post-login)

## Implementation Decisions
- **Owns.** LoyalFans' rig site entry, readers and Mirror plan; a LoyalFans mirror generator with its guard; the LoyalFans Manager route module, frame and nav group; the `loyalfans_manager` Agency flag.
- **Interfaces.** The rig's verbs and the Capture manifest, unchanged. The generator's command line follows the Fansly one (`--capture`, `--plan`, `--out`, `--check`).
- **Schema.** None.
- **Contracts.** The generated pages table keeps the Fansly table's shape.
- **Read-POST list.** MYM's version as it is: a per-site set of exact (host, path), one gate branch after the refusals and On-open replies, its own `read_post` decision in the log, re-checked by the audit. No body-key pin and no body logging: Passes parked that after three review rounds. A halt line already names host, path and query keys; the bundle call site shows the body. A path that can also write, or any doubt, stays off the list.
- An unknown GET passes the gate, and this site has GET writes: the tracer checks every passed GET path against the bundle. A path holding an id or slug is never listed. One exception (09): our own creator's profile photo and video grids, passed only for the handle the identity reader proved on this root; no other slug path may follow it. Socket.IO polling is refused by path, and so is the thread read until ticket 14 proves it marks nothing.
- `POST auth/refresh-token` stays refused: each sitting starts on a fresh token.
- The rig hardening from `feat/fanfix-prep` is taken as it is (from main if merged, else its generic commits), never rewritten.
- Sockets stay closed (ADR-0065). LoyalFans' inbox comes over REST, so pages still fill.
- Generator and guard are copies (ADR-0066).
- Never pressed: tax forms, payout details, start broadcast, any confirm button, anything that costs money.

## Testing Decisions
- Gate verdict function, audit and drive tables (`fansly/test_capture_gate.py`, `fansly/test_capture_drive.py`).
- Generator command line on fixtures and a planted-leak fixture (prior art: `fanslyMirrorGenerator.test.ts`).
- Route function on fixture tables (prior art: `fansly-mirror-route.test.ts`).
- Settings and flag tables (prior art: the `privacy_manager` rows).
- Running app through `verify-app`.

## Acceptance
```sh
CAPTURE_SITE=loyalfans python3 fansly/capture/gate.py plan --check
node scripts/loyalfans-mirror.mjs --check
cd app && pnpm exec vitest related --run lib/loyalfans-mirror-route.ts lib/loyalfans-mirror-pages.ts components/shell/useFlags.ts
# manual: verify-app --loyalfans on founder, screenshots linked in the thread
```

## Depends on
Phase 02's read-neutrality rows (ticket 14) before any thread opens. Nothing else: a Relay no-go does not stop the Mirror. The picked Creator's identity in the frame is its own small ticket (04) after both lanes.

## Out of Scope
- Filling pages with real data and any write (recipe steps 7–8): their own planning runs.
- Fan-side pages, stores, studio (managed-creator) pages, live broadcast.
- A shared mirror generator: ADR-0066.

## Further Notes
- ASSUMPTION: a wrongly listed read POST on the sandbox costs at most a read mark on a sandbox chat. That is why every send, delete, follow, tip and payment path is on a never-list test.
- ASSUMPTION: the site runs in the rig Chrome without a bot check. If not, the sitting moves to Browserbase.

## Review
Reviewer: codex (blind call, then draft call) + six-hats, 2026-12-25. Numbers in brackets are build tickets, all done except 28 (`docs/spec/loyalfans/notes/28-sale-kinds.md`); notes removed 2026-12-30.

- accept: Socket.IO polling GETs passed the gate → refused by path (02).
- accept: audit passed a mark-read GET → audit re-checks refused paths (02).
- partial: refuse every unproved API GET. 104 GET sites were read in the bundle and the writers are refused by name; only the thread read is unproved, so it is refused until 14. Tracer checks each passed GET (07).
- accept: upload keys in the saved `/me` body → blanked by the recorder (01).
- accept: every asset skipped, build id empty → fixed before login (01).
- accept: two identities in one manifest → refused (01); every handle scrubbed (10).
- accept: a landing on `/login` proves little here, the login is a dialog → a save needs a proved identity (08).
- accept: tracer could not pass an audit without an unread reader → identity reader in 06, passing audit in 08.
- accept: `missing` was allowed on required rows → optional rows only, with the opener tried (09).
- accept: guard rules for LoyalFans' own person and message markup would be guessed → generic kinds now (05), own rules on the real capture (10).
- accept: a path holding an id or slug would land in git → never listed (07), except the two own-profile grids, listed as a prefix with the handle kept out of git (09).
- accept: frame waited for registration, so a Relay no-go stopped the Mirror → joined later in 04.
- accept: flag and route module merged (03).
- partial: test redirects, workers, popups and gate death against a local receiver. Already covered for every site by the rig's tests; no LoyalFans-only copy.
- reject: "live free actions conflict with the no-write capture": they are separate runs on the sandbox accounts, allowed by the recipe and the owner; the gate is not loosened.
