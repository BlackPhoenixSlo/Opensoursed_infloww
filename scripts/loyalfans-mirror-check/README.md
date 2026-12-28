# loyalfans-mirror-check

Headless checks for LoyalFans Manager (the mirrored creator UI under `/loyalfans-manager/`), on Privacy's checker:
`mocks.py` loads `scripts/privacy-mirror-check/mocks.py` and rebinds its platform constants, `render.py` and `dark.py` run
Privacy's scripts on them, `clickall.py` and `mock_stack.py` import Privacy's sweep, classifier, lock and restore. What
each does, and the network rules (a request off localhost or a non-GET from the frame is aborted and fails the run), is in
`scripts/privacy-mirror-check/README.md`; only the differences are here. A change in that dir needs both stacks.

    nice -n 10 venv/bin/python scripts/loyalfans-mirror-check/mock_stack.py
    nice -n 10 venv/bin/python scripts/loyalfans-mirror-check/mock_stack.py "clickall.py --plant-dead" "navigate.py --frame-flag-off"

`mock_stack.py` derives a made-up capture (`derive_fixture.py`), generates it into the app, starts Next on port 3093 (dist
dir `.next/loyalfans-mock-check`), runs the four checks and puts tree and pages table back. Backup, `next.log`, reports
and screenshots are in `.scratch/loyalfans-mirror-check/`; the lock is shared with Privacy's stack.

| check | on top of Privacy's | switches that must turn it red |
|---|---|---|
| `render.py --supplied <names.json> [--plan <plan.json>] [--real-tree]` | every plan page missing from the pages table, one State under a mirrored parent and one under a missing parent must show exactly "This page is not in LoyalFans Manager yet.", no reason from `loyalfans-mirror-not-captured.ts` and no frame; `--supplied` (the generator's file) is the identity scan. A State no page links to needs an entry with a reason in `DEEP_LINK_ONLY` (`mocks.py`; `DEEP_LINK_ONLY_REAL` with `--real-tree`); an entry whose State has an opener or is gone fails. A State whose opener is hidden on a desktop needs an entry with a reason in `HIDDEN_OPENERS_REAL` (its close too: `ONE_WAY_REAL`, the wire itself must still be there); an entry a reachable wire contradicts fails. A wire that shows only on hover is hovered first. An overlay fails when its front backdrop cannot be reached; a lower one may be covered by the dialog above it | `--plant-uncaptured`, `--plant-reason`, `--plant-unlisted`, `--plant-stale-listed`, `--plant-redirect`, `--plant-remote-img`, `-post`, `-ip`, `-name`, `-form`, `-preconnect`, `-srcdoc-post`, `--empty-table` |
| `navigate.py` | own script: States reachable from home open and close, two in-frame links and two browser backs, bare landing, `settings` redirect, flag off, denied role | `--frame-flag-off` |
| `dark.py` | home, a thread, settings | `--force-light-paint` |
| `clickall.py [--jobs 2] [--viewports desktop,phone] [--pages <glob>] [--real-tree]` | always strict; waits 4 s for a reaction (Privacy 0.6 s: `next dev` on a loaded box reported live links as dead); `app-header` is shared chrome, listed with pages `*`; controls with one class are one row only when their attributes, links and inputs are the same, whatever their text; a selected tab gets no free pass; a viewport with nothing judged fails, a page without a control (unless `WORDS_ONLY` names it and it shows text: phone `scheduled-posts` says only "Nothing to show") and any answer of 400 or more from our own server too; a plant needs `home` among the pages. Limits: of twins with the same attributes, links and inputs only the first is clicked; a list entry covers every control of its class on its page (one that loses its link there is not told apart from a listed neighbour) | `--plant-dead`, `--plant-click-post`, `--plant-broken-answer`, `--plant-twin`, `--plant-selected`, `--plant-input` |

Every control the sweep finds ends alive, inert with an entry in `INERT`, or fails. An entry's kind is `site-disabled` (does
nothing on the live site either), `not-yet` (its target is not mirrored) or `covered` (unreachable, with `covered_by`), and
always has a reason; an entry nothing used fails the run, per page. Off screen is not a reason: such a control fails, unless it sits in a fixed panel
wholly off screen (a closed drawer), which shows as `parked <panel>` and still needs an entry.

A control that should open a mirrored page but has no address of its own goes in `scripts/loyalfans-mirror/links.json`
(`{pages?: [globs], sel, to}` or `{pages?, sel, labels: {<start of its text>: <page>}}`); the generator (`--links`) refuses a
rule whose target or page glob is not captured or that matches nothing. A recipe in the openers file wins over it.

Real tree: start Next on 3093 yourself, run the checks with `--real-tree`. `clickall.py --real-tree` reads `inert_real.json`
(groups of one kind and reason, `controls: {<signature>: [pages]}`; shared header and menus use `*`) and prints each unlisted control as `unlisted: <signature> | <dead or what covers it> | <pages> | <viewports> | <count>`;
labels are blanked there and in the report, so the output can be pasted into the list. Every check with `--real-tree` prints
and logs known mirror pages by path, any other URL as its host, and no page error text.

Unit tests, one file per process: `test_loyalfans_{clickall,mock_stack,navigate}.py`.
