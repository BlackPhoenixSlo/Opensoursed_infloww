# Platform triage

Which site becomes Platform #2. Recipe step 0 (`docs/platform-recipe.md`) writes one row here per site; the owner picks from this table. Terms follow `CONTEXT.md` → Platforms.

## Triage marks

Every scorecard cell except Notes holds exactly one mark, written `<mark> <evidence>`:

| Mark | Means | Evidence it carries |
|---|---|---|
| O | seen logged out on the wire | page, and request host or header name (never a value) |
| D | public doc | URL and `YYYY-MM-DD` |
| OC | owner-confirmed | `owner YYYY-MM-DD` |
| P | asked, pending | who was asked and `YYYY-MM-DD` |
| U | unknown | nothing (bare `U`) |

Training-knowledge remarks are T notes in the Notes column. A T note is never a mark and never moves a cell off U.

Notes also record where each candidate came from. A provenance note is not a mark and is evidence for no column.

Id, time and money units are not columns: they stay unknown until recipe step 3's capture fills the site's Trap list.

## Scorecard

Rows in triage order: Fanvue first, then the other owner-named sites, then the rest. Every cell is U: no observation has been made yet.

Columns:

- Step 0: signing headers; challenge and where it fires; API host and style; websocket.
- Cost: official creator API (access requirements, creator operations covered); login method; creator DMs and mass messages; creator-side sales visibility; currency and language.
- Gates: accounts/KYC; roster demand; Infloww lists it; terms text (D, the owner judges it).

| Site | Signing headers | Challenge (where) | API host + style | Websocket | Official creator API | Login method | Creator DMs + mass messages | Creator-side sales visibility | Currency + language | Accounts/KYC | Roster demand | Infloww lists it | Terms text | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Fanvue | U | U | U | U | U | U | U | U | U | U | U | U | U | owner-named |
| MYM | U | U | U | U | U | U | U | U | U | U | U | U | U | owner-named as "MCM", read as MYM |
| privacy.com.br | U | U | U | U | U | U | U | U | U | U | U | U | U | owner-named |
| LoyalFans | U | U | U | U | U | U | U | U | U | U | U | U | U | named in `web/src/blog/onlyfans-alternatives.md` |
| FanCentro | U | U | U | U | U | U | U | U | U | U | U | U | U | named in `web/src/blog/onlyfans-alternatives.md` |
| ManyVids | U | U | U | U | U | U | U | U | U | U | U | U | U | candidate source: Infloww blog alternatives list |
| Just for Fans | U | U | U | U | U | U | U | U | U | U | U | U | U | candidate source: Infloww blog alternatives list |
| Fanfix | U | U | U | U | U | U | U | U | U | U | U | U | U | T: candidate from training knowledge only |
| Passes | U | U | U | U | U | U | U | U | U | U | U | U | U | T: candidate from training knowledge only |

## Triage run limits

Step 0 is its own run, invoked by the owner with network allowed. It may only:

- stay logged out: no signup, no form submit, no captcha;
- stop at the first challenge, and record the page and the point where it fired;
- open the landing page, the login page, one public creator profile, public help and public developer docs;
- record request hosts and header names, never values (no header, cookie, query or body value);
- write nothing under any `capture/out/`.

Findings go into the scorecard cells as marks.

## Eligibility

A site is eligible only when all three hold:

- creator DMs exist: D or O;
- accounts are possible: OC;
- no challenge fired on the in-scope pages: O.

A U on any of the three leaves the site ineligible. An ineligible site is never ranked.

## Ranking

Eligible sites rank by roster demand (OC) first, then by an evidenced integration route only. Creator traffic nobody has seen counts as unknown, never as cheap. When no site is eligible the doc reads "insufficient evidence" and nothing is ranked.

Ties and the final pick are the owner's. This doc never picks site #2.

## Open questions

- An official-API site: a whole Shim, or an API client behind the Backend contract?
- Account-id prefixing stays parked through recipe step 3.
- Whether Fanvue is called site #2 or #3 is naming only.

## Status

Insufficient evidence: every row is U, so no site is eligible.
