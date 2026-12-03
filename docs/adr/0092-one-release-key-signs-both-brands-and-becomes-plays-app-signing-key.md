# One Release key signs both Brands and becomes Play's app signing key

**Status: proposed** (2026-12-01, `.scratch/android-app/issues/04` §7, `/05` §3–4; listed in the map's assumptions to veto).

Phase 1 ships Sideload APKs from the existing download pages, and Play comes later. Android updates an installed app in place only when the package name and signing certificate both match, and a certificate can never be changed for apps already installed. A reader will expect either one key per Brand, or Play generating the key when the app is first uploaded. We decided one owner-made Release key (`~/.config/inflowwww/android-release.jks`, alias `release`, RSA 4096, outside the repo, read from `ANDROID_KEYSTORE*` env) signs both Brands' release APKs. In Play phase 2 the owner imports that same key as each app's **app signing key** through Play's PEPK export, and signs AABs with a separate, resettable Upload key. We chose it because a Play-generated key would differ from the sideload certificate, so every sideloaded install would need an uninstall to move to Play. Per-Brand keys would double the backups and wizard steps the owner must keep safe, for no gain while both Brands have one owner. The costs: losing the Release key ends updates for every install of both Brands, so the Android wizard verifies a restored backup's fingerprint before anything ships. Handing one Brand to a separate owner later cannot split the key, so that Brand would need a new package name. A release build without the keystore fails and points at the wizard, while debug builds always work.

## Considered Options

- **Play-generated app signing key.** Rejected: it breaks in-place updates from the Sideload APK.
- **One key per Brand.** Rejected for now: twice the keys to back up, and it only pays off if a Brand changes owner.
