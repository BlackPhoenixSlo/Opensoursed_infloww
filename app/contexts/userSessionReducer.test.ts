import { describe, expect, it } from "vitest";

import type { AuthedUserDTO } from "./UserContext";
import {
  REVALIDATE_COOLDOWN_MS, decideUserSession, gateScreen, initialUserSession, probeAction,
  type GateScreen, type MeOutcome, type ProbePhase, type UserSessionAction, type UserSessionEffect,
  type UserSessionState,
} from "./userSessionReducer";

const ALICE: AuthedUserDTO = { user_id: "u1", username: "alice" };
const BOB: AuthedUserDTO = { user_id: "u2", username: "bob" };
const DROP: UserSessionEffect = { type: "dropInline" };

function run(actions: UserSessionAction[], from: UserSessionState = initialUserSession) {
  const effects: UserSessionEffect[] = [];
  const state = actions.reduce((s, a) => {
    const step = decideUserSession(s, a);
    effects.push(...step.effects);
    return step.state;
  }, from);
  return { state, effects };
}

const bootedWith = (snapshot: AuthedUserDTO | null) => run([{ type: "bootStart", snapshot }]).state;
const signedIn = run([{ type: "bootStart", snapshot: null }, { type: "bootOk", user: ALICE }]).state;
const revalidating = run([{ type: "revalidateStart", hidden: false }], signedIn).state;
const unreachable = run([{ type: "bootStart", snapshot: null }, { type: "bootNetErr" }]).state;
const held = run([{ type: "bootStart", snapshot: ALICE }, { type: "bootNetErr" }]).state;
const settled: UserSessionState = { ...initialUserSession, boot: "settled" };
const NO_CHATTER = { present: false, loading: false };
const CHATTER = { present: true, loading: false };

describe("the three rules", () => {
  it.each<[string, UserSessionState, UserSessionAction, GateScreen]>([
    ["net error during revalidate keeps the user signed in", revalidating, { type: "revalidateNetErr" }, "signed-in"],
    ["net error during boot (snapshot painted) keeps the painted user signed in", bootedWith(ALICE), { type: "bootNetErr" }, "signed-in"],
    ["net error during boot (no snapshot) shows the retry state", bootedWith(null), { type: "bootNetErr" }, "retry"],
    ["401 during boot signs out", bootedWith(ALICE), { type: "bootAuthErr" }, "login"],
    ["401 during revalidate signs out", revalidating, { type: "revalidateAuthErr" }, "login"],
  ])("%s", (_name, from, action, want) => {
    expect(gateScreen(decideUserSession(from, action).state, NO_CHATTER)).toBe(want);
  });
});

describe("gateScreen", () => {
  it.each<[string, UserSessionState, { present: boolean; loading: boolean; unreachable?: boolean }, GateScreen]>([
    ["boot probing, nothing painted: wait", bootedWith(null), NO_CHATTER, "loading"],
    ["boot probing over a snapshot: signed in", bootedWith(ALICE), NO_CHATTER, "signed-in"],
    ["settled, nobody: the sign-in form", settled, NO_CHATTER, "login"],
    ["unreachable: the retry screen", unreachable, NO_CHATTER, "retry"],
    ["settled owner-null but chatter probe unreachable: the retry screen", settled, { present: false, loading: false, unreachable: true }, "retry"],
    ["owner signed in while chatter probe unreachable: stays signed in", signedIn, { present: false, loading: false, unreachable: true }, "signed-in"],
    ["the chatter probe still running: wait", settled, { present: false, loading: true }, "loading"],
    ["owner signed in while chatter probe still running: stays signed in", signedIn, { present: false, loading: true }, "signed-in"],
    ["boot snapshot over owner while chatter probe still running: stays signed in", bootedWith(ALICE), { present: false, loading: true }, "signed-in"],
    ["unreachable but a chatter is signed in: signed in", unreachable, CHATTER, "signed-in"],
    ["settled, a chatter: signed in", settled, CHATTER, "signed-in"],
  ])("%s", (_name, s, chatter, want) => {
    expect(gateScreen(s, chatter)).toBe(want);
  });
});

describe("probeAction sorts /auth/me outcomes", () => {
  const thrown = new TypeError("Failed to fetch");
  it.each<[ProbePhase, MeOutcome, UserSessionAction]>([
    ["boot", { type: "answered", user: ALICE }, { type: "bootOk", user: ALICE }],
    ["boot", { type: "answered", user: null }, { type: "bootOk", user: null }],
    ["boot", { type: "refused", status: 401 }, { type: "bootAuthErr" }],
    ["boot", { type: "refused", status: 403 }, { type: "bootBlocked" }],
    ["boot", { type: "refused", status: 500 }, { type: "bootNetErr" }],
    ["boot", { type: "refused", status: 502 }, { type: "bootNetErr" }],
    ["boot", { type: "refused", status: 429 }, { type: "bootNetErr" }],
    ["boot", { type: "netError", error: thrown }, { type: "bootNetErr" }],
    ["revalidate", { type: "answered", user: BOB }, { type: "revalidateOk", user: BOB }],
    ["revalidate", { type: "refused", status: 401 }, { type: "revalidateAuthErr" }],
    ["revalidate", { type: "refused", status: 403 }, { type: "revalidateNetErr" }],
    ["revalidate", { type: "refused", status: 503 }, { type: "revalidateNetErr" }],
    ["revalidate", { type: "netError", error: thrown }, { type: "revalidateNetErr" }],
  ])("%s %j -> %j", (phase, outcome, want) => {
    expect(probeAction(phase, outcome)).toEqual(want);
  });
});

const BOOT_PROBE: UserSessionEffect[] = [{ type: "dropProbes" }, { type: "fetchMe", phase: "boot" }];

describe("bootStart", () => {
  it.each<[string, AuthedUserDTO | null, Partial<UserSessionState>]>([
    ["no snapshot: the gate stays shut, nobody painted", null, { user: null, boot: "probing", painted: null }],
    ["a snapshot paints it and opens the gate", ALICE, { user: ALICE, boot: "probing", painted: ALICE }],
  ])("%s, and probes /auth/me", (_name, snapshot, want) => {
    const { state, effects } = run([{ type: "bootStart", snapshot }]);
    expect(state).toMatchObject(want);
    expect(effects).toEqual(BOOT_PROBE);
  });

  it("an effect re-run while the boot probe is in flight drops it and probes again", () => {
    const step = decideUserSession(bootedWith(ALICE), { type: "bootStart", snapshot: ALICE });
    expect(step.state).toEqual(bootedWith(ALICE));
    expect(step.effects).toEqual(BOOT_PROBE);
  });

  it.each<[string, UserSessionState]>([
    ["signed in", signedIn],
    ["mid-revalidation: its answer still lands and clears the in-flight flag", revalidating],
    ["signed out", settled],
  ])("once the boot settled, a no-op (%s)", (_name, from) => {
    for (const snapshot of [null, ALICE]) {
      const step = decideUserSession(from, { type: "bootStart", snapshot });
      expect(step.state).toBe(from);
      expect(step.effects).toEqual([]);
    }
  });
});

describe("the boot probe settles the boot and decides", () => {
  it.each<[string, AuthedUserDTO | null, UserSessionAction, AuthedUserDTO | null, UserSessionEffect[]]>([
    ["bootOk, no snapshot", null, { type: "bootOk", user: ALICE }, ALICE, [{ type: "snapshot", user: ALICE }]],
    ["bootOk, same user as the snapshot: no wipe", ALICE, { type: "bootOk", user: ALICE }, ALICE,
      [{ type: "snapshot", user: ALICE }]],
    ["bootOk, another user than the snapshot: wipe first", ALICE, { type: "bootOk", user: BOB }, BOB,
      [DROP, { type: "wipeCaches" }, { type: "snapshot", user: BOB }]],
    ["bootOk null (signed-out cookie) over a snapshot: signed out, no wipe", ALICE, { type: "bootOk", user: null },
      null, [DROP, { type: "snapshot", user: null }]],
    ["bootAuthErr over a snapshot: signed out", ALICE, { type: "bootAuthErr" }, null,
      [DROP, { type: "snapshot", user: null }]],
    ["bootAuthErr, no snapshot: signed out", null, { type: "bootAuthErr" }, null,
      [{ type: "snapshot", user: null }]],
  ])("%s", (_name, snapshot, action, user, effects) => {
    const step = decideUserSession(bootedWith(snapshot), action);
    expect(step.state).toEqual({ ...settled, user });
    expect(step.effects).toEqual(effects);
  });

  it("bootNetErr with no snapshot: nobody shown, unreachable", () => {
    const step = decideUserSession(bootedWith(null), { type: "bootNetErr" });
    expect(step.state).toEqual({ ...initialUserSession, boot: "unreachable" });
    expect(step.effects).toEqual([]);
  });

  it("bootNetErr over a snapshot: the painted user stays shown, the boot re-probes in the background with backoff", () => {
    const step = decideUserSession(bootedWith(ALICE), { type: "bootNetErr" });
    expect(step.state).toEqual({ ...initialUserSession, user: ALICE, boot: "unreachable", painted: ALICE, retries: 1 });
    expect(step.effects).toEqual([{ type: "retryBoot", ms: 2_000 }]);
    const RETRY: UserSessionAction = { type: "bootStart", snapshot: null };
    const { state, effects } = run([RETRY, { type: "bootNetErr" }, RETRY, { type: "bootNetErr" }], step.state);
    expect(state).toMatchObject({ user: ALICE, retries: 3 });
    expect(effects.filter((e) => e.type === "retryBoot")).toEqual([{ type: "retryBoot", ms: 4_000 }, { type: "retryBoot", ms: 8_000 }]);
  });

  it.each<[string, UserSessionAction, GateScreen]>([
    ["the relay answers 401: signed out", { type: "bootAuthErr" }, "login"],
    ["the relay answers the painted user: signed in, backoff reset", { type: "bootOk", user: ALICE }, "signed-in"],
  ])("held over a restart, then %s", (_name, answer, want) => {
    const { state } = run([{ type: "bootStart", snapshot: null }, answer], held);
    expect(gateScreen(state, NO_CHATTER)).toBe(want);
    expect(state.retries).toBe(0);
  });
});

describe("revalidateStart (focus / visible)", () => {
  it.each<[string, UserSessionState, boolean, boolean]>([
    ["signed in, visible: probes", signedIn, false, true],
    ["signed out, visible: probes", settled, false, true],
    ["hidden tab: no-op", signedIn, true, false],
    ["a revalidation already in flight: no double fetch", revalidating, false, false],
    ["the boot probe in flight over a snapshot: no-op, its answer decides", bootedWith(ALICE), false, false],
    ["the boot probe in flight, nothing painted: no-op", bootedWith(null), false, false],
    ["the retry state: no-op, only Retry re-runs the boot", unreachable, false, false],
    ["the retry state, hidden: no-op", unreachable, true, false],
  ])("%s", (_name, from, hidden, fetches) => {
    const step = decideUserSession(from, { type: "revalidateStart", hidden });
    if (fetches) {
      expect(step.effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);
      expect(step.state).toEqual({ ...from, revalidating: true });
    } else {
      expect(step.effects).toEqual([]);
      expect(step.state).toBe(from);
    }
  });

  it("two focus events back to back fetch once", () => {
    const { effects } = run(
      [{ type: "revalidateStart", hidden: false }, { type: "revalidateStart", hidden: false }], signedIn,
    );
    expect(effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);
  });

  it("only the boot probe answers a boot: a focus during it adds no revalidate answer", () => {
    const { state, effects } = run([
      { type: "bootStart", snapshot: ALICE },
      { type: "revalidateStart", hidden: false },
      { type: "bootNetErr" },
    ]);
    expect(effects).toEqual([...BOOT_PROBE, { type: "retryBoot", ms: 2_000 }]);
    expect(gateScreen(state, NO_CHATTER)).toBe("signed-in");
  });

  it("a focus while unreachable keeps a signed-in chatter's shell up", () => {
    const { state, effects } = run([{ type: "revalidateStart", hidden: false }], unreachable);
    expect(effects).toEqual([]);
    expect(gateScreen(state, CHATTER)).toBe("signed-in");
  });

  it("skips focus revalidation inside REVALIDATE_COOLDOWN_MS unless forced or after a net error", () => {
    const t0 = 1_000_000;
    const booted = run([{ type: "bootStart", snapshot: null }, { type: "bootOk", user: ALICE, at: t0 }]).state;

    const tooSoon = decideUserSession(booted, { type: "revalidateStart", hidden: false, now: t0 + REVALIDATE_COOLDOWN_MS - 1 });
    expect(tooSoon.effects).toEqual([]);
    expect(tooSoon.state).toBe(booted);

    const forced = decideUserSession(booted, { type: "revalidateStart", hidden: false, now: t0 + 100, force: true });
    expect(forced.effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);

    const due = decideUserSession(booted, { type: "revalidateStart", hidden: false, now: t0 + REVALIDATE_COOLDOWN_MS });
    expect(due.effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);

    const afterErr = decideUserSession(due.state, { type: "revalidateNetErr" }).state;
    const retry = decideUserSession(afterErr, { type: "revalidateStart", hidden: false, now: t0 + REVALIDATE_COOLDOWN_MS + 1 });
    expect(retry.effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);
  });

  it("keeps the same user object reference when revalidation answers identical user data", () => {
    const step = decideUserSession(revalidating, { type: "revalidateOk", user: { ...ALICE }, at: 5000 });
    expect(step.state.user).toBe(ALICE);
  });
});

describe("from the retry state, Retry (bootStart, no snapshot) is the boot again", () => {
  const RETRY: UserSessionAction = { type: "bootStart", snapshot: null };

  it("waits on the gate, keeps what was painted, probes as boot", () => {
    const step = decideUserSession(unreachable, RETRY);
    expect(step.state).toEqual({ ...unreachable, boot: "probing" });
    expect(step.effects).toEqual(BOOT_PROBE);
    expect(gateScreen(step.state, NO_CHATTER)).toBe("loading");
  });

  it("an answer of another user than the first paint still wipes", () => {
    const { state, effects } = run([RETRY, { type: "bootOk", user: BOB }], held);
    expect(state).toEqual({ ...settled, user: BOB });
    expect(effects.slice(-2)).toEqual([{ type: "wipeCaches" }, { type: "snapshot", user: BOB }]);
  });

  it("an answer of the painted user: signed in, no wipe", () => {
    const { state, effects } = run([RETRY, { type: "bootOk", user: ALICE }], held);
    expect(state).toEqual({ ...settled, user: ALICE });
    expect(effects.slice(BOOT_PROBE.length)).toEqual([{ type: "snapshot", user: ALICE }]);
  });

  it("failing again goes back to the retry state", () => {
    const { state } = run([RETRY, { type: "bootNetErr" }], unreachable);
    expect(state).toEqual(unreachable);
  });
});

describe("the revalidate probe: a network error keeps the user, an auth error signs out", () => {
  it.each<[string, UserSessionAction, AuthedUserDTO | null, UserSessionEffect[]]>([
    ["revalidateNetErr: user kept, snapshot untouched", { type: "revalidateNetErr" }, ALICE, []],
    ["revalidateAuthErr: signed out", { type: "revalidateAuthErr" }, null, [DROP, { type: "snapshot", user: null }]],
    ["revalidateOk null: signed out", { type: "revalidateOk", user: null }, null, [DROP, { type: "snapshot", user: null }]],
    ["revalidateOk same user: adopted", { type: "revalidateOk", user: ALICE }, ALICE,
      [{ type: "snapshot", user: ALICE }]],
    ["revalidateOk another user: adopted WITHOUT a wipe (only boot wipes)", { type: "revalidateOk", user: BOB }, BOB,
      [DROP, { type: "snapshot", user: BOB }]],
  ])("%s", (_name, action, user, effects) => {
    const step = decideUserSession(revalidating, action);
    expect(step.state).toEqual({ ...signedIn, user, revalidating: false });
    expect(step.effects).toEqual(effects);
  });

  it("after any outcome the next focus probes again", () => {
    for (const outcome of [
      { type: "revalidateNetErr" },
      { type: "revalidateAuthErr" },
      { type: "revalidateOk", user: ALICE },
    ] satisfies UserSessionAction[]) {
      const { effects } = run([outcome, { type: "revalidateStart", hidden: false }], revalidating);
      expect(effects.at(-1)).toEqual({ type: "fetchMe", phase: "revalidate" });
    }
  });
});

describe("unused inline answers drop on any change of signed-in user", () => {
  it.each<[string, UserSessionState, UserSessionAction, boolean]>([
    ["revalidation adopts another user", revalidating, { type: "revalidateOk", user: BOB }, true],
    ["revalidation keeps the same user", revalidating, { type: "revalidateOk", user: ALICE }, false],
    ["revalidation 401 signs out", revalidating, { type: "revalidateAuthErr" }, true],
    ["logout from a signed-in user", signedIn, { type: "logout" }, true],
    ["confirmed as another user", signedIn, { type: "confirmed", user: BOB }, true],
    ["confirmed as the same user", signedIn, { type: "confirmed", user: ALICE }, false],
    ["confirmed from nobody", settled, { type: "confirmed", user: BOB }, false],
    ["boot answers over a painted snapshot of another user", bootedWith(ALICE), { type: "bootOk", user: BOB }, true],
    ["revalidation net error", revalidating, { type: "revalidateNetErr" }, false],
  ])("%s", (_name, from, action, drops) => {
    expect(decideUserSession(from, action).effects.some((e) => e.type === "dropInline")).toBe(drops);
  });
});

describe("principals from the flows (login, logout, impersonation) supersede the probes", () => {
  it.each<[string, UserSessionAction, AuthedUserDTO | null, AuthedUserDTO | null]>([
    ["confirmed user: committed and snapshotted", { type: "confirmed", user: BOB }, BOB, BOB],
    ["logout (logout, chatter flip, stopImpersonating to no one): signed out, snapshot cleared", { type: "logout" },
      null, null],
    ["unconfirmed impersonation stub: shown, never snapshotted", { type: "unconfirmed", user: BOB }, BOB, null],
  ])("%s", (_name, action, user, snapshot) => {
    for (const from of [signedIn, revalidating, bootedWith(ALICE), bootedWith(null), unreachable]) {
      const step = decideUserSession(from, action);
      expect(step.state).toEqual({ ...settled, user });
      expect(step.effects).toEqual([
        ...(from.user && from.user.user_id !== user?.user_id ? [DROP] : []), { type: "dropProbes" },
        { type: "snapshot", user: snapshot }]);
    }
  });

  it.each<[string, UserSessionAction, GateScreen]>([
    ["logout from the retry state: the sign-in form", { type: "logout" }, "login"],
    ["confirmed from the retry state: signed in", { type: "confirmed", user: ALICE }, "signed-in"],
  ])("%s", (_name, action, want) => {
    expect(gateScreen(decideUserSession(unreachable, action).state, NO_CHATTER)).toBe(want);
  });

  it("after a logout mid-revalidate, the next focus probes again", () => {
    const { effects } = run([{ type: "logout" }, { type: "revalidateStart", hidden: false }], revalidating);
    expect(effects.at(-1)).toEqual({ type: "fetchMe", phase: "revalidate" });
  });
});

describe("the banner: the sign-in form at once over an unsettled boot", () => {
  const CHATTER_LOADING = { present: false, loading: true };
  const BOOT: UserSessionAction = { type: "bootStart", snapshot: null };
  const RETRY: UserSessionAction = { type: "bootStart", snapshot: null };
  const answer = (o: MeOutcome) => probeAction("boot", o);
  const R403 = answer({ type: "refused", status: 403 });
  const R401 = answer({ type: "refused", status: 401 });
  const NET = answer({ type: "netError", error: new TypeError("Failed to fetch") });
  const SLOW: UserSessionAction = { type: "probeSlow" };

  it.each<[string, UserSessionAction[], { present: boolean; loading: boolean }, GateScreen, UserSessionState["banner"]]>([
    ["boot 403: the sign-in form + blocked banner", [BOOT, R403], NO_CHATTER, "login", "blocked"],
    ["boot 403 while the chatter probe runs: still the form", [BOOT, R403], CHATTER_LOADING, "login", "blocked"],
    ["boot 403 over a snapshot: the form, nobody shown", [{ type: "bootStart", snapshot: ALICE }, R403], NO_CHATTER,
      "login", "blocked"],
    ["Retry while blocked: the form stays up while it probes", [BOOT, R403, RETRY], CHATTER_LOADING, "login", "blocked"],
    ["Retry while blocked, 200 user: the shell", [BOOT, R403, RETRY, answer({ type: "answered", user: ALICE })],
      NO_CHATTER, "signed-in", null],
    ["Retry while blocked, 200 null: the plain form", [BOOT, R403, RETRY, answer({ type: "answered", user: null })],
      NO_CHATTER, "login", null],
    ["Retry while blocked, 401: the plain form", [BOOT, R403, RETRY, R401], NO_CHATTER, "login", null],
    ["Retry while blocked, 403 again: the banner stays", [BOOT, R403, RETRY, R403], NO_CHATTER, "login", "blocked"],
    ["Retry while blocked, net error: the retry screen", [BOOT, R403, RETRY, NET], NO_CHATTER, "retry", null],
    ["probing, not slow, chatter loading: wait", [BOOT], CHATTER_LOADING, "loading", null],
    ["slow: the sign-in form + slow banner", [BOOT, SLOW], NO_CHATTER, "login", "slow"],
    ["slow while the chatter probe runs: still the form", [BOOT, SLOW], CHATTER_LOADING, "login", "slow"],
    ["slow, then a chatter answers present: signed in", [BOOT, SLOW], CHATTER, "signed-in", "slow"],
    ["slow then 200 user: the shell", [BOOT, SLOW, answer({ type: "answered", user: ALICE })], NO_CHATTER,
      "signed-in", null],
    ["slow then 200 null: the plain form", [BOOT, SLOW, answer({ type: "answered", user: null })], NO_CHATTER,
      "login", null],
    ["slow then 401: the plain form", [BOOT, SLOW, R401], NO_CHATTER, "login", null],
    ["slow then 403: the blocked banner", [BOOT, SLOW, R403], NO_CHATTER, "login", "blocked"],
    ["slow then net error (the 15 s abort): the banner stays", [BOOT, SLOW, NET], CHATTER_LOADING, "login", "slow"],
    ["slow, net error, Retry: the form stays up", [BOOT, SLOW, NET, RETRY], CHATTER_LOADING, "login", "slow"],
    ["Retry while blocked goes slow: the slow banner", [BOOT, R403, RETRY, SLOW], NO_CHATTER, "login", "slow"],
    ["slow over a snapshot: no-op, the warm shell stays", [{ type: "bootStart", snapshot: ALICE }, SLOW], NO_CHATTER,
      "signed-in", null],
    ["slow after the boot settled: no-op", [BOOT, answer({ type: "answered", user: ALICE }), SLOW], NO_CHATTER,
      "signed-in", null],
    ["slow after a plain net error (retry screen): no-op", [BOOT, NET, SLOW], NO_CHATTER, "retry", null],
    ["a login from under the banner: signed in, banner gone", [BOOT, R403, { type: "confirmed", user: ALICE }],
      NO_CHATTER, "signed-in", null],
    ["slow then 200 user, chatter hung: the shell", [BOOT, SLOW, answer({ type: "answered", user: ALICE })],
      CHATTER_LOADING, "signed-in", null],
    ["slow then 200 null, chatter hung: the plain form stays", [BOOT, SLOW, answer({ type: "answered", user: null })],
      CHATTER_LOADING, "login", null],
    ["slow then 401, chatter hung: the plain form stays", [BOOT, SLOW, R401], CHATTER_LOADING, "login", null],
    ["slow then 403, chatter hung: the blocked banner", [BOOT, SLOW, R403], CHATTER_LOADING, "login", "blocked"],
    ["Retry while blocked, 200 null, chatter hung: the plain form stays",
      [BOOT, R403, RETRY, answer({ type: "answered", user: null })], CHATTER_LOADING, "login", null],
    ["Retry while blocked, 401, chatter hung: the plain form stays", [BOOT, R403, RETRY, R401], CHATTER_LOADING,
      "login", null],
    ["Retry while blocked, 200 user, chatter hung: the shell", [BOOT, R403, RETRY, answer({ type: "answered", user: ALICE })],
      CHATTER_LOADING, "signed-in", null],
    ["a login from under the banner, chatter hung: the shell", [BOOT, SLOW, { type: "confirmed", user: ALICE }],
      CHATTER_LOADING, "signed-in", null],
    ["logout after the banner: the gate waits on the chatter probe again",
      [BOOT, SLOW, { type: "confirmed", user: ALICE }, { type: "logout" }], CHATTER_LOADING, "loading", null],
  ])("%s", (_name, actions, chatter, screen, banner) => {
    const { state } = run(actions);
    expect(state.banner).toBe(banner);
    expect(gateScreen(state, chatter)).toBe(screen);
  });

  it.each<[string, AuthedUserDTO | null, UserSessionAction[]]>([
    ["boot 403 over a snapshot", ALICE, [R403]],
    ["boot 403, Retry, 403 over a snapshot", ALICE, [R403, RETRY, R403]],
    ["slow", null, [SLOW]],
    ["slow then net error", null, [SLOW, NET]],
  ])("%s neither signs in nor out: no snapshot effect, painted kept", (_name, snapshot, actions) => {
    const { state, effects } = run([{ type: "bootStart", snapshot }, ...actions]);
    expect(effects.filter((e) => e.type === "snapshot")).toEqual([]);
    expect(state.painted).toEqual(snapshot);
    expect(state.user).toBeNull();
  });

  it.each<[string, UserSessionAction[]]>([
    ["slow, the probe still running", [BOOT, SLOW]],
    ["Retry from blocked, its probe still running", [BOOT, R403, RETRY]],
  ])("Retry under a banner while %s: a no-op (that probe's late answer is applied)", (_name, actions) => {
    const s = run(actions).state;
    expect(decideUserSession(s, RETRY)).toEqual({ state: s, effects: [] });
  });

  it("formUp: set with the banner, kept through the boot's answers, off on the retry screen", () => {
    expect(run([BOOT]).state.formUp).toBe(false);
    expect(run([BOOT, SLOW]).state.formUp).toBe(true);
    expect(run([BOOT, R403]).state.formUp).toBe(true);
    expect(run([BOOT, SLOW, R401]).state.formUp).toBe(true);
    expect(run([BOOT, R403, RETRY, NET]).state.formUp).toBe(false);
    expect(run([BOOT, NET]).state.formUp).toBe(false);
  });

  it("Retry while blocked probes as boot (non-blocking: banner kept)", () => {
    const blocked = run([BOOT, R403]).state;
    const step = decideUserSession(blocked, RETRY);
    expect(step.state).toEqual({ ...blocked, boot: "probing" });
    expect(step.effects).toEqual(BOOT_PROBE);
  });

  it("a focus while blocked probes nothing: only Retry re-runs the boot", () => {
    const blocked = run([BOOT, R403]).state;
    expect(decideUserSession(blocked, { type: "revalidateStart", hidden: false })).toEqual({ state: blocked, effects: [] });
  });

  it("a revalidation's 403 keeps the signed-in user, like a network error", () => {
    const step = decideUserSession(revalidating, probeAction("revalidate", { type: "refused", status: 403 }));
    expect(step.state).toEqual({ ...signedIn, revalidating: false });
    expect(step.effects).toEqual([]);
    expect(gateScreen(step.state, NO_CHATTER)).toBe("signed-in");
  });

  it("a forced revalidate while hidden or already revalidating clears checkedAt so the next focus probes inside the 30s cooldown", () => {
    const stamped = { ...signedIn, checkedAt: 100_000 };
    const hiddenForce = decideUserSession(stamped, { type: "revalidateStart", hidden: true, now: 101_000, force: true });
    expect(hiddenForce.effects).toEqual([]);
    expect(hiddenForce.state.checkedAt).toBeNull();

    const nextFocus = decideUserSession(hiddenForce.state, { type: "revalidateStart", hidden: false, now: 102_000 });
    expect(nextFocus.state.revalidating).toBe(true);
    expect(nextFocus.effects).toEqual([{ type: "fetchMe", phase: "revalidate" }]);

    const inFlightForce = decideUserSession(
      { ...stamped, revalidating: true },
      { type: "revalidateStart", hidden: false, now: 101_000, force: true },
    );
    expect(inFlightForce.effects).toEqual([{ type: "dropProbes" }, { type: "fetchMe", phase: "revalidate" }]);
    expect(inFlightForce.state.checkedAt).toBeNull();
    expect(inFlightForce.state.revalidating).toBe(true);

    const hiddenInFlightForce = decideUserSession(
      { ...stamped, revalidating: true },
      { type: "revalidateStart", hidden: true, now: 101_000, force: true },
    );
    expect(hiddenInFlightForce.effects).toEqual([{ type: "dropProbes" }]);
    expect(hiddenInFlightForce.state.checkedAt).toBeNull();
    expect(hiddenInFlightForce.state.revalidating).toBe(false);

    const bootForce = decideUserSession(bootedWith(ALICE), { type: "revalidateStart", hidden: false, now: 101_000, force: true });
    expect(bootForce.effects).toEqual([DROP, { type: "dropProbes" }, { type: "fetchMe", phase: "boot" }]);

    const hiddenBootForce = decideUserSession(bootedWith(ALICE), { type: "revalidateStart", hidden: true, now: 101_000, force: true });
    expect(hiddenBootForce.effects).toEqual([DROP, { type: "dropProbes" }]);
    expect(hiddenBootForce.state.bootStale).toBe(true);
    const wakeBoot = decideUserSession(hiddenBootForce.state, { type: "revalidateStart", hidden: false, now: 102_000 });
    expect(wakeBoot.effects).toEqual([DROP, { type: "dropProbes" }, { type: "fetchMe", phase: "boot" }]);
    expect(wakeBoot.state.bootStale).toBeUndefined();
  });
});
