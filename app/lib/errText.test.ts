import { describe, expect, it } from "vitest";

import { cellModeReason } from "@/lib/sendFailure";

import { errText } from "./errText";

describe("errText", () => {
  it.each<[string, unknown, string | undefined, string]>([
    ["an Error's message", new Error("relay 500"), undefined, "relay 500"],
    ["an Error's message beats a given fallback", new Error("relay 500"), "save failed", "relay 500"],
    ["an Error with no message, a given fallback", new Error(""), "save failed", "save failed"],
    ["a non-Error", "down", undefined, "down"],
    ["nothing, the default fallback", undefined, undefined, "failed"],
    ["nothing, a given fallback", null, "save failed", "save failed"],
    ["an Error with no message, the default fallback", new Error(""), undefined, "failed"],
    ["null, the default fallback", null, undefined, "failed"],
    ["an object with a message is not an Error", { message: "nope" }, undefined, "[object Object]"],
    ["a thrown string beats the fallback", "down", "save failed", "down"],
    ["a lack code reads plain", new Error("platform_lacks:unsend_message"), undefined, "unsend message: not on this platform"],
    ["a lack code with a target suffix", new Error("platform_lacks:pin_message:fan=7"), undefined, "pin message: not on this platform"],
    ["a not_built code reads plain", new Error("not_built:block_user"), undefined, "block user: not available on this platform yet"],
    ["an unknown Platform code", new Error("platform_unknown:send_message"), undefined, "This Creator's platform isn't recognised"],
    ["a method-prefixed lack code", new Error("unsend_message: platform_lacks:unsend_message"), undefined, "unsend message: not on this platform"],
    ["a method-prefixed not_built code", new Error("block_user: not_built:block_user"), undefined, "block user: not available on this platform yet"],
    ["a thrown code string", "platform_lacks:renewal_state", undefined, "Subscription renewal: not on this platform"],
    ["already plain text passes through", new Error("unsend message: not on this platform"), undefined, "unsend message: not on this platform"],
    ["a cell_mode lack code", new Error("platform_lacks:send_mass_message:cell_mode"), undefined, cellModeReason()],
    ["a method-prefixed cell_mode code", new Error("send_mass_message: platform_lacks:send_mass_message:cell_mode"), undefined, cellModeReason()],
    ["a code mid-word is not a code", new Error("xplatform_lacks:y"), undefined, "xplatform_lacks:y"],
  ])("%s", (_name, e, fallback, want) => {
    expect(errText(e, fallback)).toBe(want);
  });
});
