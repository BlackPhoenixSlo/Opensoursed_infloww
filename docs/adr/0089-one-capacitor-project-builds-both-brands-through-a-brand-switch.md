# One Capacitor project builds both Brands through a Brand switch

**Status: superseded for iOS by ADR-0091 (one iOS app)** (2026-12-03: iOS is one app, Inflowwww, and the Server setting picks the host; the switch only ever applies `inflowwww` to iOS). Android keeps one flavor per Brand (ADR-0091 Android flavors). Proposed 2026-12-01, `.scratch/ios-app/issues/04`.

Each Brand ships as a separate Brand app with their own bundle id, name, icon, colours and server URL, mirroring `desktop/brands/`. We decided one Capacitor project at `mobile/` (iOS in `mobile/ios`, Android in `mobile/android`) holds the native code for both, and a Brand switch (`mobile/scripts/brand.mjs <brand>`) applies one Brand before `cap sync`. On iOS it writes a generated `Brand.xcconfig` that both build configurations take as their base; the pbxproj carries no literal bundle id or version, and Info.plist reads the display name from it (Android uses Gradle flavors over the same `brands/`). We chose it because the Brands differ only in data, so one set of Swift, plugins and `Package.swift` cannot drift, and `cap sync` does not stamp a bundle id anyway (measured). The costs: a reader opening the Xcode project finds no bundle id; the working tree holds one Brand at a time, so an archive can carry the wrong one, which is why `build-ios.sh` asserts the archived bundle id, server URL and brand name and `brand.mjs` refuses a `BRAND` env that disagrees with its argument. Two near-identical apps from one developer account also risk a 4.3(a) duplicate rejection; the fallback is shipping Inflowwww first and moving the other Brand to a separate developer account or to one app with a server picker.

## Considered Options

- **One Capacitor project per Brand.** Rejected: duplicated native code that drifts.
- **One app with a server picker.** Kept as the 4.3(a) fallback only: the owner asked for two branded apps.
