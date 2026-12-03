# The Native shell loads the hosted app by server.url and bundles only an Offline page

**Status: accepted** (2026-12-01, owner starting decision; `.scratch/ios-app/map.md` Destination, `.scratch/ios-app/issues/01`, `/03`).

Both Brand apps must pass App Review, whose guideline 4.2 rejects "a repackaged website", so a reader will expect native screens or at least a bundled web build. We decided the Native shell is a Capacitor 8 project whose web view loads its Brand's Deployment over the network (`server.url`, e.g. https://app.inflowwww.com), unchanged in layout; the only bundled page is the Offline page. Native value is APNs push, App lock, the share sheet and the photo picker. The hosted page reaches native plugins through the bridge Capacitor injects into the remote page (`window.Capacitor`, verified in ticket 01), so `app/` adds no Capacitor npm package and finds the shell at runtime (`app/lib/nativeShell.ts`). We chose it because the owner ruled out a UI rewrite, the Next app cannot run without the Relay and its server routes, and one web deploy then updates every installed app with no store release. The costs: the 4.2 / 2.5.2 rejection risk rests on the native features and the review notes; anything App Review objects to must be kept out of the shell by web code (ADR-0090), and a web deploy reaches reviewed apps live; offline is the Offline page only; WKWebView runs no service worker without App-Bound Domains, so Web Push cannot work in the shell and native push is required (ADR-0088). Capacitor 8 rather than 9 is a version pin (9 needs Xcode 27, i.e. macOS Tahoe; this Mac is Sequoia), not part of this decision.

## Considered Options

- **Bundle a static export of `app/`.** Rejected: the Next app needs the Relay and server routes; it would also need a store release per web change.
- **Native screens.** Rejected: owner ruled out a UI rewrite.
- **Trusted Web Activity on Android** (from the Android sibling map): would reuse Web Push with no Relay change. Rejected there: the owner chose Capacitor with relay-sent push, and iOS needs the same native-push seam anyway.
