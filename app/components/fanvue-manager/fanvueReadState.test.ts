import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";

import { fanvueReadState, type ReadState } from "./fanvueReadState";

const err = (status: number, detail: unknown) => new RelayError(status, { detail }, typeof detail === "string" ? detail : JSON.stringify(detail));
const isEmpty = (d: unknown) => Array.isArray(d) && d.length === 0;

describe("fanvueReadState", () => {
  it.each<[string, { isPending: boolean; error: unknown; data: unknown }, ReadState]>([
    ["pending", { isPending: true, error: null, data: undefined }, { kind: "loading" }],
    ["empty", { isPending: false, error: null, data: [] }, { kind: "empty" }],
    ["ready", { isPending: false, error: null, data: [1] }, { kind: "ready", data: [1] }],
    ["5xx", { isPending: false, error: err(503, "upstream unavailable"), data: undefined }, { kind: "failed" }],
    ["4xx", { isPending: false, error: err(404, "not found"), data: undefined }, { kind: "failed" }],
    ["network", { isPending: false, error: new TypeError("Failed to fetch"), data: undefined }, { kind: "failed" }],
    ["501 with reason", { isPending: false, error: err(501, "platform_lacks:payout_history"), data: undefined }, { kind: "lacks", reason: "platform_lacks:payout_history" }],
    ["501 not_built", { isPending: false, error: err(501, "not_built:earnings_chart"), data: undefined }, { kind: "not_wired", reason: "not_built:earnings_chart" }],
    ["501 without the prefix", { isPending: false, error: err(501, "not implemented"), data: undefined }, { kind: "failed" }],
    ["502 reauth", { isPending: false, error: err(502, { error: "reauth_required", message: "Reconnect Fanvue" }), data: undefined }, { kind: "reauth" }],
    ["502 other", { isPending: false, error: err(502, { upstream_status: 500 }), data: undefined }, { kind: "failed" }],
    ["an error while keeping old data", { isPending: false, error: err(503, "x"), data: [1] }, { kind: "failed" }],
  ])("%s", (_, q, want) => {
    expect(fanvueReadState(q, isEmpty)).toEqual(want);
  });
});
