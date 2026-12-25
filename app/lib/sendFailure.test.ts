import { describe, expect, it } from "vitest";

import {
  cellModeReason, lacksReason, NOT_YET_REASON, PAUSED_REASON, parseSendFailure, plainReason, TIMED_OUT_REASON, UNCERTAIN_REASON, UNREACHABLE_REASON,
} from "./sendFailure";
import { codeText, platformRefusalText } from "./refusalDetail";

function relayBody(upstream: unknown) {
  return { detail: { upstream_status: 400, upstream_body: JSON.stringify(upstream) } };
}

const OF_400 = {
  error: {
    code: 0,
    message: "Something wrong with attached media, please try to upload it again",
    payload: { removeFromInputMediaIds: [3468787295] },
  },
  errors: {
    mediaFiles: ["Something wrong with attached media, please try to upload it again"],
  },
};

describe("parseSendFailure", () => {
  it("reads the reason AND the refused id from one wrapped 400", () => {
    expect(parseSendFailure(relayBody(OF_400))).toEqual({
      reason: "Something wrong with attached media, please try to upload it again",
      refusedMediaIds: [3468787295],
    });
  });

  it("keeps every id when OF names more than one", () => {
    const two = {
      ...OF_400,
      error: { ...OF_400.error, payload: { removeFromInputMediaIds: [3468787295, 3667292993] } },
    };
    expect(parseSendFailure(relayBody(two)).refusedMediaIds).toEqual([3468787295, 3667292993]);
  });

  it("still surfaces OF's sentence when it names no ids", () => {
    const bare = { error: { code: 0, message: "Cannot send message to this user" } };
    expect(parseSendFailure(relayBody(bare))).toEqual({
      reason: "Cannot send message to this user",
      refusedMediaIds: undefined,
    });
  });

  it("prefers the relay's OWN refusal — and marks the ids IT names", () => {
    const resale = {
      detail: {
        error: "owned_photos",
        message: "3 of 4 photos here are ones this fan already paid for. "
          + "A priced set needs at least 2 he has not seen.",
        owned_media: [4390218143, 3992451982, 4006142762],
      },
    };
    expect(parseSendFailure(resale)).toEqual({
      reason: resale.detail.message,
      refusedMediaIds: [4390218143, 3992451982, 4006142762],
    });
  });

  it("still answers with just the sentence when our block names no ids", () => {
    expect(parseSendFailure({ detail: { message: "already owned" } })).toEqual({
      reason: "already owned",
      refusedMediaIds: undefined,
    });
  });

  it("degrades to nothing rather than throwing on a truncated / non-json body", () => {
    expect(parseSendFailure({ detail: { upstream_body: '{"error":{"payl' } })).toEqual({});
    expect(parseSendFailure({ detail: { upstream_body: "<html>502</html>" } })).toEqual({});
    expect(parseSendFailure(undefined)).toEqual({});
    expect(parseSendFailure(null)).toEqual({});
  });

  it.each<[string, unknown, string | undefined]>([
    ["OF plain-text refusal → its sentence", { upstream_status: 400, upstream_body: "fan blocked you" }, "fan blocked you"],
    ["OF plain-text, padded → trimmed", { upstream_status: 403, upstream_body: "  Access denied \n" }, "Access denied"],
    ["network → friendly, no proxy host", { upstream_status: "network", upstream_body: "Failed to connect to px.example:8080" }, UNREACHABLE_REASON],
    ["proxy_unreachable → friendly, no proxy host", { upstream_status: "proxy_unreachable", upstream_body: "CONNECT px.example:8080 refused" }, UNREACHABLE_REASON],
    ["upstream timeout → friendly", { upstream_status: "timeout", upstream_body: "Operation timed out after 30000 ms via px.example" }, TIMED_OUT_REASON],
    ["network without a body → friendly", { upstream_status: "network" }, UNREACHABLE_REASON],
    ["relay-side text (send_budget_spent) → nothing", { upstream_status: "send_budget_spent", upstream_body: "budget spent" }, undefined],
    ["plain text with no status → nothing", { upstream_body: "px.example:8080 refused" }, undefined],
    ["prototype key as status → nothing", { upstream_status: "toString", upstream_body: "x y" }, undefined],
  ])("plain-text upstream body: %s", (_label, detail, reason) => {
    expect(parseSendFailure({ detail }).reason).toBe(reason);
  });

  it("drops junk entries instead of putting NaN on the bubble", () => {
    const junk = { error: { payload: { removeFromInputMediaIds: [3468787295, "nope", null, 0] } } };
    expect(parseSendFailure(relayBody(junk)).refusedMediaIds).toEqual([3468787295]);
  });

  it.each([
    ["the relay lost the outcome", { detail: { upstream_status: 504, op_state: "uncertain" } }],
    ["a resubmit of an unknown op", { detail: { error: "op_uncertain", op_id: "a" } }],
    ["a resubmit while the first is in flight", { detail: { error: "op_pending", op_id: "a" } }],
    ["a Fanvue 201 with no message id", { detail: {
      upstream_status: 201, upstream_body: "no_message_uuid", op_state: "uncertain",
      message: "Fanvue may have sent this. Check the chat before sending again.",
    } }],
  ])("marks %s as uncertain", (_label, body) => {
    expect(parseSendFailure(body)).toEqual({ reason: UNCERTAIN_REASON, uncertain: true });
  });

  it("writes_paused is Sending paused: not uncertain, no retry flag beyond paused", () => {
    expect(parseSendFailure({ detail: { error: "writes_paused" } })).toEqual({ reason: PAUSED_REASON, paused: true });
    expect(PAUSED_REASON).toMatch(/^Nothing went out/);
  });

  it("a definite refusal is not uncertain", () => {
    expect(parseSendFailure(relayBody(OF_400)).uncertain).toBeUndefined();
    expect(parseSendFailure({ detail: { error: "stale_cell_gen" } }).uncertain).toBeUndefined();
  });
});

describe("plainReason", () => {
  it.each([
    ["not_built:send_message", undefined, undefined, NOT_YET_REASON],
    ["platform_lacks:schedule_message", undefined, undefined, lacksReason()],
    [undefined, 501, undefined, NOT_YET_REASON],
    ["not_built:send_mass_message:list_kind", 501, "Fanvue", "Not available on Fanvue yet"],
    ["platform_lacks:schedule_mass_message", 501, "Fanvue", "Fanvue doesn't support this"],
    ["platform_lacks:send_mass_message:cell_mode", 503, "Privacy", cellModeReason("Privacy")],
    ["send_mass_message: platform_lacks:send_mass_message:cell_mode", 503, "Fansly", cellModeReason("Fansly")],
    ["platform_lacks:send_mass_message:list_gone", 501, "Fanvue", "That list no longer exists."],
    ["platform_lacks:send_mass_message:list_incomplete", 501, "Fanvue", "Couldn't read the whole list. Nothing was sent. Try again."],
    ["platform_lacks:send_mass_message:audience_empty", 501, "Fanvue", "No one is left on this list to send to. Nothing was sent."],
    ["platform_lacks:send_mass_message:contact_guard:3", 501, "Fanvue", "3 fans on this list must be left out and Fanvue can't skip them. Nothing was sent."],
    ["platform_lacks:schedule_mass_message:contact_guard:1", 501, undefined, "1 fan on this list must be left out and this platform can't skip them. Nothing was sent."],
    ["send_mass_message: platform_lacks:send_mass_message:audience_changed", 501, "Fanvue", "The list changed while sending. Nothing went out. Try again."],
    ["platform_lacks:cancel_scheduled_mass_message:audience_unknown", 501, "Fanvue", "Can't tell who this scheduled mass reaches, so it can't be cancelled here."],
    ["platform_lacks:x", 501, "Fanvue", "Fanvue doesn't support this"],
    [undefined, 502, "Fanvue", "HTTP 502"],
    ["Fan blocked you", 400, undefined, "Fan blocked you"],
    [undefined, undefined, undefined, undefined],
  ])("%s / %s / %s → %s", (reason, status, platform, want) => {
    expect(plainReason(reason, status, platform)).toBe(want);
  });

  it("a string detail from a refused send reads plainly", () => {
    expect(parseSendFailure({ detail: "not_built:send_message" })).toEqual({ reason: NOT_YET_REASON });
    expect(parseSendFailure({ detail: "platform_lacks:send_message" })).toEqual({ reason: lacksReason() });
  });

  it("any other string detail keeps the old fallthrough", () => {
    expect(parseSendFailure({ detail: "Not Found" })).toEqual({});
  });
});

describe("a platform_lacks suffix reads one sentence in every translator", () => {
  const fans = (n: string, platform: string) => `${n} fans on this list must be left out and ${platform} can't skip them. Nothing was sent.`;
  it.each<[string, string, string]>([
    ["platform_lacks:send_mass_message:cell_mode", cellModeReason(), cellModeReason("Fanvue")],
    ["send_mass_message: platform_lacks:send_mass_message:cell_mode", cellModeReason(), cellModeReason("Fanvue")],
    ["platform_lacks:send_mass_message:list_gone", "That list no longer exists.", "That list no longer exists."],
    ["platform_lacks:send_mass_message:list_incomplete", "Couldn't read the whole list. Nothing was sent. Try again.", "Couldn't read the whole list. Nothing was sent. Try again."],
    ["platform_lacks:send_mass_message:audience_empty", "No one is left on this list to send to. Nothing was sent.", "No one is left on this list to send to. Nothing was sent."],
    ["platform_lacks:send_mass_message:contact_guard:3", fans("3", "this platform"), fans("3", "Fanvue")],
    ["send_mass_message: platform_lacks:send_mass_message:audience_changed", "The list changed while sending. Nothing went out. Try again.", "The list changed while sending. Nothing went out. Try again."],
    ["platform_lacks:cancel_scheduled_mass_message:audience_unknown", "Can't tell who this scheduled mass reaches, so it can't be cancelled here.", "Can't tell who this scheduled mass reaches, so it can't be cancelled here."],
  ])("%s", (code, bare, onFanvue) => {
    expect([plainReason(code), codeText(code), platformRefusalText(code, null)]).toEqual([bare, bare, bare]);
    expect([plainReason(code, 501, "Fanvue"), platformRefusalText(code, "fanvue")]).toEqual([onFanvue, onFanvue]);
  });

  it("a plain platform_lacks code keeps each translator's own sentence", () => {
    const code = "platform_lacks:x";
    expect([plainReason(code), plainReason(code, 501, "Fanvue"), codeText(code), platformRefusalText(code, "fanvue")])
      .toEqual([lacksReason(), lacksReason("Fanvue"), "x: not on this platform", "x: not on Fanvue"]);
  });
});
