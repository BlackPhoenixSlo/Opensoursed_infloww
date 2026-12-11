import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { createRef, type ReactElement } from "react";
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => ({ accountId: null }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/sendPerf", async (orig) => {
  const real = await orig<typeof import("@/lib/sendPerf")>();
  return { ...real, startScriptsOpen: vi.fn(real.startScriptsOpen) };
});

import { resetComposerHarness, routeRelay } from "./composerTestHarness";
import { TemplatePicker, type TemplatePickerAnchor } from "./TemplatePicker";
import { startScriptsOpen } from "@/lib/sendPerf";
import { renderWithProviders, settled } from "@/test-utils";

beforeEach(() => {
  resetComposerHarness();
  vi.mocked(startScriptsOpen).mockClear();
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: [] }));
  routeRelay("/messages/templates", () => []);
});
afterEach(cleanup);

it("starts one scripts.open op per mount when opened from an external pill", async () => {
  const anchor: TemplatePickerAnchor = { rootRef: createRef(), buttonRef: createRef(), pillClicks: 1 };
  const ui = (): ReactElement => <TemplatePicker accountId="acct-1" onPick={vi.fn()} messagesPro externalAnchor={anchor} />;
  const { rerender } = renderWithProviders(ui());
  for (let i = 0; i < 5; i++) rerender(ui());
  await settled();
  expect(vi.mocked(startScriptsOpen)).toHaveBeenCalledTimes(1);
});
