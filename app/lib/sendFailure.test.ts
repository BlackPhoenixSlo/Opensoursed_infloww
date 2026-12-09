import { describe, expect, it } from "vitest";

import { lacksReason, NOT_YET_REASON, PAUSED_REASON, parseSendFailure, plainReason, UNCERTAIN_REASON } from "./sendFailure";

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

  it("drops junk entries instead of putting NaN on the bubble", () => {
    const junk = { error: { payload: { removeFromInputMediaIds: [3468787295, "nope", null, 0] } } };
    expect(parseSendFailure(relayBody(junk)).refusedMediaIds).toEqual([3468787295]);
  });

  it.each([
    ["the relay lost the outcome", { detail: { upstream_status: 504, op_state: "uncertain" } }],
    ["a resubmit of an unknown op", { detail: { error: "op_uncertain", op_id: "a" } }],
    ["a resubmit while the first is in flight", { detail: { error: "op_pending", op_id: "a" } }],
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
