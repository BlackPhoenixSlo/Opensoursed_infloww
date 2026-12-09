# The Fanvue Manager is an original UI on the Official API, not a scrubbed copy of Fanvue's

**Status: proposed** (2026-11-30, owner decision relayed in `.scratch/fanvue-manager-ui/PLAN.md`; supersedes `.scratch/fanvue-manager-mirror/LAUNCH.md`).

The OF and Fansly Managers are Mirrors: a capture of the platform's logged-in web UI, scrubbed and served in a frame (ADR-0006, ADR-0065, ADR-0066), and the Fanvue plan had the capture rig, routes and sitting ready to do the same. We decided the Fanvue Manager is instead an original UI: Manager pages built from the app's own components and design tokens, one per In-scope route, reading only the Official API through the Relay's Read surface, which is the OF-shaped `/api/of/v2/*` routes the Fanvue Shim answers (ADR-0053) plus Fanvue-only reads behind one adapter. Fanvue is looked at only through its public API docs; the logged-in site is never captured, no Fanvue markup, CSS, font or icon enters the tree, the capture rig stays untouched, and only the Managers' route, flag, nav and identity plumbing is reused, never their generated pages. We chose this because a Mirror redistributes Fanvue's UI in a tree that ships to public (the icon and font licence question was still open), and Fanvue's API policy §5.1.10 bars automating its website outside the API, which a capture sitting over CDP does. With no captured content there is nothing for a Leak guard to scrub or a Never-public path to hold back. The cost: the pages do not look like Fanvue, so an operator used to Fanvue relearns the layout; every page is hand-built, not generated; and a Fanvue-only field the OF shape has no slot for needs a Fanvue-only read.

ASSUMPTION: reusing the OF-shaped routes, rather than a Fanvue-shaped app client, follows the Relay thread's measured house precedent (rung 3, `.scratch/fanvue-manager-ui/relay-read-surface.md`); overturned if Relay ticket 12 serves Fanvue JSON for the main reads.

## Considered Options

- **Capture and scrub, as the OF and Fansly mirrors.** Rejected: redistributes Fanvue's UI and drives its logged-in site, which §5.1.10 bars.
- **An app client reading Fanvue's own JSON for every page.** Rejected: every Platform reaches the app through the OF-shaped routes and existing hooks; only reads with no OF route take the Fanvue shape.
