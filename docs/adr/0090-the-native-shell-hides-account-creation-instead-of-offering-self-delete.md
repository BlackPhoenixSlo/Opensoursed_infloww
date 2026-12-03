# The Native shell hides account creation instead of offering in-app account deletion

**Status: proposed** (2026-12-01, `.scratch/ios-app/issues/05` 5.1.1(v), `/03` hidden list; listed in the map's assumptions to veto).

App Review guideline 5.1.1(v) requires in-app account deletion from any app that lets people create an account. The hosted app can create logins in several places, and a reader will see the web code drop them inside the shell for no visible reason. We decided the hosted app, when `inNativeShell()`, hides every account creation path (register mode incl. `/login?mode=register`, invite registration, the employee "Create login"), plus purchase, tip and buy links (the expired-trial dialog, billing tip and wallets) and desktop download links; browsers are unchanged, and a vitest with a stubbed shell asserts each entry point is absent. Accounts stay created by the Agency on the website. We chose it because building self-delete means a Relay delete-and-purge path and its own review, while not creating accounts in-app removes the requirement; hiding purchases likewise keeps in-app purchase rules (3.1.1) out of scope. The costs: every new creation or purchase path in the web app must also hide in the shell or the next review fails, so this falsifier test must grow with it; if Apple still asks for deletion, self-delete is parked for the owner.

## Considered Options

- **In-app self-delete.** Parked: larger build, not required while nothing in the app creates an account.
