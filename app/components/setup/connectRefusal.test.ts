import { describe, expect, it } from "vitest";

import { connectRefusal, refusalOrRaw } from "@/components/setup/connectRefusal";

describe("connectRefusal", () => {
  it.each<[string, unknown, string | null]>([
    ["the server's own message wins", { detail: { error: "left", message: "Removed on Monday." } }, "Removed on Monday."],
    ["a code with no message", { detail: { error: "no_proxy_refused", account_id: "1" } }, "This Creator has no proxy. Add one first, then try again."],
    ["a bare code string", { detail: "proxy_binding_conflict" }, "Another Creator just took that proxy. Try again."],
    ["prose stays", { detail: "proxy binding changed during login; retry" }, "proxy binding changed during login; retry"],
    ["a lack code string reads as a sentence", { detail: "platform_lacks:remote_login" }, "remote login: not on this platform"],
    ["an unknown bare code string is named in a sentence", { detail: "new_thing" }, "The server refused this (new_thing). Ask the owner."],
    ["an unknown code is named in a sentence", { detail: { error: "new_thing" } }, "The server refused this (new_thing). Ask the owner."],
    ["no detail", null, null],
    ["a proxy's HTML page", "<html>", null],
    ["a validation list", { detail: [{ msg: "field required" }] }, null],
  ])("%s", (_name, body, want) => {
    expect(connectRefusal(409, body)).toBe(want);
  });

  it("shows the raw answer when it holds no refusal", () => {
    expect(refusalOrRaw(502, "<html>")).toBe("<html>");
    expect(refusalOrRaw(500, null)).toBe("null");
  });
});
