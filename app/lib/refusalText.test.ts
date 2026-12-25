import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";
import { errorCode, refusalText } from "@/lib/refusalText";
import { cellModeReason } from "@/lib/sendFailure";
import type { AccountPlatform } from "@/lib/platform";

const bare = (detail: string, status = 501) => new RelayError(status, { detail }, detail);
const shim = (detail: string) => new RelayError(501, { ok: false, error: "fanvue", detail }, detail);

describe("refusalText names the Creator's Platform", () => {
  it.each<[string, RelayError, AccountPlatform | undefined, string]>([
    ["mapped lack on Fanvue", bare("platform_lacks:pin_message"), "fanvue", "Fanvue has no message pinning"],
    ["mapped lack, shim body form", shim("platform_lacks:pin_message"), "fanvue", "Fanvue has no message pinning"],
    ["mapped lack with a target suffix", bare("platform_lacks:pin_message:fan=7"), "fanvue", "Fanvue has no message pinning"],
    ["send field on Fansly", bare("platform_lacks:locked_text"), "fansly", "Fansly has no locked text"],
    ["unproven on Fanvue", bare("platform_lacks:send_mass_message"), "fanvue", "Not yet checked on Fanvue"],
    ["route prose on Fanvue", bare("pin message: not on this platform"), "fanvue", "pin message: not on Fanvue"],
    ["route prose on Fansly", bare("restrict: not on this platform"), "fansly", "restrict: not on Fansly"],
    ["unmapped lack on Fanvue", bare("platform_lacks:x"), "fanvue", "x: not on Fanvue"],
    ["unmapped lack, shim body form", shim("platform_lacks:made_up_method"), "fanvue", "made up method: not on Fanvue"],
    ["OnlyFans: lack unchanged", bare("platform_lacks:pin_message"), "onlyfans", "platform_lacks:pin_message"],
    ["OnlyFans: prose unchanged", bare("pin message: not on this platform"), "onlyfans", "pin message: not on this platform"],
    ["unproven on Fansly", bare("platform_lacks:send_mass_message"), "fansly", "Not yet checked on Fansly"],
    ["object detail blocked_reason", new RelayError(501, { detail: { blocked_reason: "Nope" } }, "x"), "fanvue", "Nope"],
    ["other text unchanged", bare("Fan is not subscribed"), "fanvue", "Fan is not subscribed"],
    ["held-back method on Fanvue", bare("not_built:unsend_message"), "fanvue", "Not available on Fanvue yet"],
    ["Blocked method on Fanvue reads as its tooltip", bare("not_built:block_user"), "fanvue", "Not yet checked on Fanvue"],
    ["Blocked method, shim body form", shim("not_built:set_subscription_discount"), "fanvue", "Not yet checked on Fanvue"],
    ["Blocked method with a target suffix", bare("not_built:unblock_user:fan=7"), "fanvue", "Not yet checked on Fanvue"],
    ["Blocked method on a Capability the Platform shows", bare("not_built:gif_search"), "fansly", "Not available on Fansly yet"],
    ["OnlyFans: not_built unchanged", bare("not_built:block_user"), "onlyfans", "not_built:block_user"],
    ["no Platform: not_built unchanged", bare("not_built:block_user"), undefined, "not_built:block_user"],
    ["unregistered Platform unchanged", bare("pin message: not on this platform"), "unknown", "pin message: not on this platform"],
    ["no Platform: lack unchanged", bare("platform_lacks:pin_message"), undefined, "platform_lacks:pin_message"],
    ["no Platform: cell_mode cancel reads plain", bare("platform_lacks:cancel_scheduled_mass_message:cell_mode", 503), undefined, cellModeReason()],
    ["cell_mode on Fansly names it", bare("platform_lacks:send_mass_message:cell_mode", 503), "fansly", cellModeReason("Fansly")],
    ["OnlyFans: cell_mode reads plain", bare("platform_lacks:schedule_mass_message:cell_mode", 503), "onlyfans", cellModeReason()],
    ["no Platform: prose unchanged", bare("pin message: not on this platform"), undefined, "pin message: not on this platform"],
  ])("%s", (_n, err, platform, want) => {
    expect(refusalText(err, platform)).toBe(want);
  });
});

describe("errorCode", () => {
  it("extracts a Fanvue note conflict from a Relay response", () => {
    const err = new RelayError(409, { detail: { error: "note_block_twice", message: "Duplicate note block" } });
    expect(errorCode(err)).toBe("note_block_twice");
    expect(errorCode(bare("note_block_twice", 409))).toBeNull();
  });
});
