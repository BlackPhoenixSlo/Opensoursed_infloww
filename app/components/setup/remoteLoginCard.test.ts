import { describe, expect, it } from "vitest";

import {
  buildStartRequest, canStartLogin, computeSlowKey, INITIAL_LOGIN_CARD, isCardBusy, loginCardReducer,
  type LoginCardState,
} from "@/components/setup/remoteLoginCard";
import type { RemoteLoginStatus } from "@/components/setup/remoteLogin";

const statusOf = (over: Partial<RemoteLoginStatus>): RemoteLoginStatus => ({
  id: "job1", backend: "browserbase", state: "typing", message: "waiting", error: null, account_id: null,
  session_file: null, proxy: "none", proxy_label: "", live_view_url: null, expires_at: 0, ...over,
});

describe("remoteLoginCard reducer and helpers", () => {
  it("tracks attempt, handoff failure, direct retry on moved Cell, and activation lifecycle", () => {
    let s: LoginCardState = INITIAL_LOGIN_CARD;
    s = loginCardReducer(s, { type: "setEmail", value: " c@x.com " });
    s = loginCardReducer(s, { type: "setPassword", value: "pw" });
    expect(canStartLogin(s, { startPending: false, running: false })).toBe(true);

    s = loginCardReducer(s, { type: "started", jobId: "job1", cellAccountId: undefined });
    expect(s.password).toBe("");
    expect(s.attempt).toEqual({ jobId: "job1", cellAccountId: undefined });

    s = loginCardReducer(s, { type: "handoffStarted", accountId: "777" });
    expect(s.movedTarget).toBe("777");
    expect(s.handoffTo).toBe("777");
    expect(isCardBusy(s, { startPending: false, running: false })).toBe(true);
    expect(canStartLogin(s, { startPending: false, running: false })).toBe(false);

    s = loginCardReducer(s, { type: "startFailed", message: "not your account" });
    expect(s.handoffTo).toBeNull();
    expect(s.attempt).toBeNull();
    expect(s.movedTarget).toBe("777");
    expect(s.startError).toBe("Couldn't start the login: not your account");

    s = loginCardReducer(s, { type: "setPassword", value: "pw2" });
    const req = buildStartRequest(s, {
      password: s.password, defaultPlatform: true, platform: "onlyfans",
      keepProxy: false, initialNickname: "",
    });
    expect(req.cellAccountId).toBe("777");
    expect(req.body.expected_account_id).toBe("777");
    expect(req.body.email).toBe("c@x.com");
    expect(req.body.password).toBe("pw2");

    s = loginCardReducer(s, { type: "started", jobId: "job2", cellAccountId: "777" });
    expect(s.attempt).toEqual({ jobId: "job2", cellAccountId: "777" });

    s = loginCardReducer(s, { type: "activationStarted", accountId: "777" });
    expect(isCardBusy(s, { startPending: false, running: false })).toBe(true);
    expect(canStartLogin(s, { startPending: false, running: false })).toBe(false);

    s = loginCardReducer(s, { type: "activationFailed", accountId: "777", message: "503" });
    expect(s.activation).toEqual({ kind: "failed", accountId: "777", error: "503" });
    expect(isCardBusy(s, { startPending: false, running: false })).toBe(false);

    s = loginCardReducer(s, { type: "activationSucceeded", accountId: "777" });
    expect(s.activation).toEqual({ kind: "done", accountId: "777" });
  });

  it("keys slowKey by jobId so a second job never inherits a prior job's slow state", () => {
    const st = statusOf({ state: "typing", message: "entering credentials" });
    const k1 = computeSlowKey({ jobId: "job1", cellAccountId: undefined }, st, true);
    const k2 = computeSlowKey({ jobId: "job2", cellAccountId: "777" }, st, true);
    expect(k1).toBe("job1|typing|entering credentials");
    expect(k2).toBe("job2|typing|entering credentials");
    expect(k1).not.toBe(k2);
    expect(computeSlowKey({ jobId: "job1", cellAccountId: undefined }, statusOf({ state: "otp" }), true)).toBeNull();
    expect(computeSlowKey({ jobId: "job1", cellAccountId: undefined }, st, false)).toBeNull();
  });

  it("buildStartRequest omits platform for default OnlyFans and includes it for Fansly", () => {
    const s: LoginCardState = { ...INITIAL_LOGIN_CARD, email: "u@x.com", password: "pw" };
    const ofReq = buildStartRequest(s, {
      password: "pw", defaultPlatform: true, platform: "onlyfans",
      cellAccountId: "of-1", keepProxy: true, initialNickname: "  Mia ",
    });
    expect(ofReq.cellAccountId).toBe("of-1");
    expect(ofReq.body).toEqual({
      email: "u@x.com", password: "pw", backend: "browserbase",
      platform: undefined, proxy: "none", nickname: "Mia",
    });

    const fReq = buildStartRequest(s, {
      password: "pw", defaultPlatform: false, platform: "fansly",
      expectedAccountId: "f-9", cellAccountId: "f-9", keepProxy: false, initialNickname: "",
    });
    expect(fReq.body.platform).toBe("fansly");
    expect(fReq.body.expected_account_id).toBe("f-9");
  });
});
