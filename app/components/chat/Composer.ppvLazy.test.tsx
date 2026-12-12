import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { lazyModule } from "@/lib/lazyModule";

const gate = vi.hoisted(() => ({ ok: false, calls: 0 }));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("./chatSurfaceChunks", async (orig) => {
  const actual = await orig<typeof import("./chatSurfaceChunks")>();
  return {
    ...actual,
    ppvSectionMod: lazyModule(() => {
      gate.calls += 1;
      return gate.ok ? import("./ComposerPpvSection") : Promise.reject(new Error("stale chunk"));
    }),
  };
});

import { renderComposer, resetComposerHarness } from "./composerTestHarness";

beforeEach(() => resetComposerHarness());
afterEach(() => cleanup());

describe("Composer: PPV section chunk fails to load", () => {
  it("shows a retry instead of hiding the row, and retry loads it", async () => {
    const user = userEvent.setup();
    await renderComposer();

    await user.click(within(screen.getByRole("toolbar", { name: "Composer buttons" })).getByRole("button", { name: "PPV" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("PPV row failed to load");
    expect(screen.queryByRole("textbox", { name: "PPV price" })).toBeNull();

    gate.ok = true;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("textbox", { name: "PPV price" })).toBeInTheDocument();
    expect(screen.queryByText("PPV row failed to load")).toBeNull();
  });
});
