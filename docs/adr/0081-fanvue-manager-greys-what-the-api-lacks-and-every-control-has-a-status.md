# The Fanvue Manager greys what the Official API lacks, hides only what has no disabled state, and every control has a Control status

**Status: proposed** (2026-11-30, `.scratch/fanvue-manager-ui/PLAN.md` Phases 1 and 4; owner: "just gray out stuff we don't have in the ui or hide it outright").

ADR-0056 has the Fansly UI hide a missing Capability outright, with no disabled state or reason, and the Fansly mirror leaves its Inert controls silent (ADR-0079). The Fanvue Manager starts from a Gap table where about a tenth of the product's features have no Official API backing and every write is out of scope for now, so hiding all of it would leave pages with holes and no hint why. We decided every control on every Manager page, nav entries included, carries one Control status in a static Control table: `wired` when a Read surface read backs it, `greyed` with a reason otherwise, and `hidden` only where a disabled control would make no sense. A greyed control shows its Lacks reason, the same text the Relay's `platform_lacks:` refusal carries and read through the shared Capability presentation beside the Platform table, or, for a write Inflowwww has not built yet, the Not wired state. A test fails on any control missing from the table, so no control is ever dead. Greying is never the guard: the Relay still refuses before any side effect (ADR-0056's Side-effect gate). We chose this because the owner asked for grey first, and one table is what lets Phase 4 prove that nothing renders without a status. The cost: the Fanvue and Fansly Managers answer the same gap differently until Fansly moves to Capability presentation, and every new control needs its table row.

ASSUMPTION: ADR-0056's hide-only rule stays for Fansly; this ADR binds the Fanvue Manager only (rung 2: the owner's words name Fanvue); overturned if the owner wants Fansly greyed too, then Capability presentation already serves it.

## Considered Options

- **Hide every gap, as ADR-0056 does for Fansly.** Rejected by the owner's "gray out", and it hides that a control will come.
- **Silent controls with an outside list, as the Fansly Inert list.** Rejected: an operator clicking one sees nothing happen, and the Fanvue Manager owns its markup, so it can disable directly.
- **Per-page checks against `useCan`.** Rejected: yes-or-no gives no reason, and no single place proves every control has a status.
