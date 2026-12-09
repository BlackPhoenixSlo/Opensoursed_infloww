import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { SCRIPT_SUGGEST_IN_BUILD } from "@/lib/fanvueAiRoutes";
import { FANVUE_CONTROL_TABLE, controlTableDoc } from "@/lib/fanvueControlDoc";
import { fanvueControl } from "@/lib/fanvueControls";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

describe("docs/fanvue-manager-controls.md in a build without plugins", () => {
  it("hides the plugin-gated control at runtime", () => {
    expect(SCRIPT_SUGGEST_IN_BUILD).toBe(false);
    expect(fanvueControl("/messages?chat={chatUuid}#script-suggest")).toEqual({ status: "hidden", reason: "not in this build" });
  });

  it("still generates the committed doc, byte for byte", () => {
    const committed = readFileSync(join(__dirname, "../../docs/fanvue-manager-controls.md"), "utf8");
    expect(controlTableDoc(FANVUE_CONTROL_TABLE)).toBe(committed);
  });
});
