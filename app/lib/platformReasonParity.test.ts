import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { CAP_RELAY_METHODS, capForRefusal, capabilityPresentation } from "@/lib/capabilityPresentation";
import { platformRefusalText } from "@/lib/refusalDetail";
import { CAPABILITIES, can, platformRow, type Capability, type Platform } from "@/lib/platform";
import { RelayError } from "@/lib/relay";
import { refusalText } from "@/lib/refusalText";

type Kind = "can" | "lacks" | "unproven";
type Fixture = {
  map: Record<string, string[]>;
  refusal_caps: Record<string, Capability>;
  broadcast: Record<string, string[]>;
  platforms: Record<string, Record<string, { kind: Kind; relay: string[] }>>;
};

const FIXTURE = JSON.parse(readFileSync(resolve(__dirname, "__fixtures__/platform-reasons.json"), "utf8")) as Fixture;

const NON_METHOD = new Set(["purchase_linkage", "unproven_kind"]);
const codeName = (code: string) => code.split(":")[1];

const rowKind = (p: Platform, cap: Capability): Kind => {
  const unproven: readonly Capability[] = platformRow(p).unproven;
  return can(p, cap) ? "can" : unproven.includes(cap) ? "unproven" : "lacks";
};

const FANVUE_LACKS: Partial<Record<Capability, string>> = {
  pin_message: "Fanvue has no message pinning",
  restrict: "Fanvue has no restrict",
  chat_search: "Fanvue has no in-thread message search",
  filter_tips: "Fanvue has no tips filter",
  filter_priority: "Fanvue has no priority filter",
  rich_text: "Fanvue has no rich text",
  notifications_read: "Fanvue has no notification read marking",
  native_welcome: "This app can't read Fanvue's welcome settings",
  locked_text: "Fanvue has no locked text",
  tagged_users: "Fanvue has no tagged users",
  like_message: "Fanvue has no message likes",
  delete_chat: "Fanvue has no chat delete",
  gif_search: "Fanvue has no GIF search",
  follow: "Fanvue has no follow",
  scheduled_mass: "Fanvue picks a scheduled mass's recipients again at send time, after our audience check",
  online_subscribers: "Fanvue has no online subscriber count",
  accept_consent: "Fanvue has no consent prompts",
  reply_to_message_id: "Fanvue has no message replies",
  renewal_state: "Fanvue has no renewal state",
};

const KIND_CAPS: readonly Capability[] = ["ready_made_mass"];

describe("Reason-parity fixture", () => {
  it("the app's Relay map equals the Relay's", () => {
    expect(CAP_RELAY_METHODS).toEqual(FIXTURE.map);
  });

  it("covers every non-OnlyFans Platform row and every Capability", () => {
    expect(Object.keys(FIXTURE.platforms).sort()).toEqual(["fansly", "fanvue", "loyalfans", "privacy"]);
    for (const caps of Object.values(FIXTURE.platforms)) expect(Object.keys(caps).sort()).toEqual([...CAPABILITIES].sort());
  });

  it.each(Object.keys(FIXTURE.platforms) as Platform[])("%s: every Capability's kind equals the Relay's", (p) => {
    const got = Object.fromEntries(CAPABILITIES.map((cap) => [cap, rowKind(p, cap)]));
    const want = Object.fromEntries(CAPABILITIES.map((cap) => [cap, FIXTURE.platforms[p][cap].kind]));
    expect(got).toEqual(want);
  });

  it("Fanvue's lacked Capabilities read the exact has-no sentence, and each Relay refusal shows it", () => {
    const lacked = CAPABILITIES.filter((cap) => FIXTURE.platforms.fanvue[cap].kind === "lacks");
    expect(lacked.sort()).toEqual(Object.keys(FANVUE_LACKS).sort());
    for (const cap of lacked) {
      expect(capabilityPresentation("fanvue", cap)).toMatchObject({ kind: "lacks", reason: FANVUE_LACKS[cap] });
      if (KIND_CAPS.includes(cap)) {
        expect(FIXTURE.platforms.fanvue[cap].relay.map(capForRefusal), cap).toContain(cap);
        continue;
      }
      for (const code of FIXTURE.platforms.fanvue[cap].relay) {
        const owner = capForRefusal(code);
        expect(owner, code).toBe(cap);
        expect(capabilityPresentation("fanvue", owner!)).toMatchObject({ reason: FANVUE_LACKS[cap] });
      }
    }
  });

  it.each(Object.keys(FIXTURE.platforms))("%s: every Relay code is a known non-method or resolves to its unshown owner", (p) => {
    for (const entry of Object.values(FIXTURE.platforms[p])) {
      for (const code of entry.relay) {
        if (NON_METHOD.has(codeName(code))) {
          expect(capForRefusal(code), code).toBeNull();
          continue;
        }
        expect(FIXTURE.refusal_caps, code).toHaveProperty([codeName(code)]);
        const owner = capForRefusal(code);
        expect(owner, code).toBe(FIXTURE.refusal_caps[codeName(code)]);
        expect(FIXTURE.platforms[p][owner!].kind, code).not.toBe("can");
      }
    }
  });

  it.each(Object.keys(FIXTURE.platforms) as Platform[])("%s: every Relay and broadcast refusal reads as its control's tooltip", (p) => {
    const codes = [...Object.values(FIXTURE.platforms[p]).flatMap((e) => e.relay), ...FIXTURE.broadcast[p]];
    for (const code of codes) {
      const owner = capForRefusal(code);
      if (!owner) continue;
      const tooltip = capabilityPresentation(p, owner);
      expect(tooltip.mode, code).not.toBe("show");
      if (tooltip.mode !== "show") expect(refusalText(new RelayError(501, { detail: code }, code), p), code).toBe(tooltip.reason);
    }
  });

  it.each(Object.keys(FIXTURE.platforms))("%s: every broadcast gate refusal reads as its method's Capability", (p) => {
    expect(FIXTURE.broadcast[p].length).toBeGreaterThan(0);
    for (const code of FIXTURE.broadcast[p]) {
      expect(capForRefusal(code), code).toBe(codeName(code) === "schedule_mass_message" ? "scheduled_mass" : "mass_message");
    }
  });

  it("the Relay's Fanvue scheduled-mass refusal shows the scheduled-mass screen reason", () => {
    expect(FIXTURE.platforms.fanvue.scheduled_mass.relay).toContain("platform_lacks:schedule_mass_message");
    for (const code of FIXTURE.platforms.fanvue.scheduled_mass.relay.filter((c) => c.startsWith("platform_lacks:"))) {
      expect(platformRefusalText(code, "fanvue"), code).toBe(FANVUE_LACKS.scheduled_mass);
    }
    expect(FIXTURE.platforms.fanvue.mass_message.kind).toBe("unproven");
    expect(FIXTURE.platforms.fansly.scheduled_mass.kind).toBe("unproven");
  });
});

describe("Automation-kind Capabilities", () => {
  it.each([
    ["fanvue", "ready_made_mass", { mode: "grey", kind: "unproven", reason: "Not yet checked on Fanvue" }],
    ["fansly", "ready_made_mass", { mode: "show" }],
    ["onlyfans", "ready_made_mass", { mode: "show" }],
  ] as const)("%s %s", (p, cap, want) => {
    expect(capabilityPresentation(p, cap)).toEqual(want);
  });

  it.each([
    ["not_built:mass_premade", "ready_made_mass"],
  ])("%s reads as %s", (code, cap) => {
    expect(capForRefusal(code)).toBe(cap);
  });
});

describe("capForRefusal", () => {
  it.each(Object.entries(FIXTURE.refusal_caps))("%s resolves to %s", (name, cap) => {
    expect(capForRefusal(`platform_lacks:${name}`)).toBe(cap);
    expect(capForRefusal(`platform_lacks:${name}:fan=7`)).toBe(cap);
    expect(capForRefusal(`not_built:${name}`)).toBe(cap);
  });

  it.each([
    "platform_lacks:purchase_linkage", "not_built:unproven_kind", "platform_lacks:", "pin_message",
    "pin message: not on this platform", "platform_unknown:pin_message", "xplatform_lacks:pin_message", "",
  ])("%j resolves to nothing", (code) => {
    expect(capForRefusal(code)).toBeNull();
  });
});
