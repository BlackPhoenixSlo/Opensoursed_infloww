# The Scripts page picks its Creator from a header dropdown, not the Creator rail

**Status: proposed** (2026-12-01, `.scratch/scripts-parity/issues/03-creator-picker.md` + its review reconcile).

Since `327229025` the Growth pages pick their Creator from the shared Creator rail (`app/components/shell/CreatorRail.tsx`), and a reader will expect the Scripts page to as well. Infloww's Scripts page instead shows a header dropdown with each Creator's Script count and "All creators", and our rail costs about 260 px, which clipped row actions at 1280 px. We decided the Scripts page alone drops the rail for the Creator picker: `IfCreatorSelect` in the page header, gaining an optional `counts` map whose numbers come from the existing `GET /admin/saved-replies/overview` (a `scripts` count per account; overview failure, including Cell mode's `account_required`, just hides the count lines). "All creators" still opens the read-only All-creators view; phone uses the same dropdown on its own row. The rail component and every other page stay unchanged. We chose it because the client asked for Infloww's look on this page, and the width it frees is what the Script card's action column and Stats box need. The cost: one Growth page breaks the house picker pattern, so a change to the rail no longer reaches Scripts, and a future "make all pages consistent" pass must not restore the rail here.

ASSUMPTION: AE owner sessions are not on multi-Cell routing, so the overview answers for every Creator (rung 5); overturned if they are, then counts fan out per Cell.

## Considered Options

- **Keep the rail.** Rejected: unlike Infloww, and its width causes the 1280 px clipping.
- **Collapse the rail to icons on Scripts.** Rejected: still not Infloww's dropdown and still a page-specific rail variant.
- **Header dropdown on every Growth page.** Rejected: out of the client's ask and reverses `327229025` everywhere.
