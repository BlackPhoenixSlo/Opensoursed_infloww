# Fansly Inert controls are listed in the Click sweep, not answered in the page

**Status: proposed** (2026-11-29, `goal_fansly_clickfix.txt` Phase 1).

The OF mirror forbids a Silent control: every unwired control answers a click with the Read-only note, bound at runtime by `app/lib/ofMirrorWrites.ts` (ADR-0006). The Fansly mirror has no runtime write hooks; its frame only routes `/fansly-manager/` links and runs the Identity swap, and every click a Click sweep reports dead is either a Broken control or one whose Fansly click would write, leave for an outside site, or land on a Not-mirrored page. We decided that those Inert controls stay silent and keep Fansly's look, and that each is named with its reason in the Click sweep's Inert list (`scripts/fansly-mirror-check/clickall.py`), so the sweep reports `alive`, `dead-broken` and `inert-by-design` and a clean run has zero `dead-broken`. The page carries no marker for them, which keeps the Leak guard's tight `data-*` allowlist (`scripts/fansly-mirror/markup-policy.mjs`) and the generated pages unchanged. The cost: an operator clicking an Inert control sees nothing happen, and the list is matched by signature and page, so a recapture that renames classes turns listed controls back into `dead-broken` until the list is updated; that failure is loud, which is the point.

ASSUMPTION: the plan's "follow OF mirror precedent" is read as precedent for what counts as a write, an outside link or a Not-mirrored page, and its "allowlist in the check script, not markup hacks" as ruling out the Read-only note for now (rung 2 reading); overturned if the owner wants Fansly Inert controls to answer like the OF mirror's.

## Considered Options

- **A `data-oi-inert` marker in the generated pages.** Rejected by the plan ("not markup hacks"), and it would widen the Leak guard's attribute allowlist.
- **A runtime Read-only note, as the OF mirror.** Rejected for this effort: it needs a Fansly hook layer that does not exist, and it would turn every Inert control into an Alive click that still does nothing, hiding the gap from the sweep.
