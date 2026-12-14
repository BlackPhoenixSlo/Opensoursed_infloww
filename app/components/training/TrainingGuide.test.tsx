import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";

const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace, back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/training",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn() } };
});

import TrainingGuide, { SECTIONS } from "@/components/training/TrainingGuide";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const as = (role: string) => get.mockImplementation(() => Promise.resolve({
  me: { role, name: "Tess" }, persona: { name: "Mia", bio: "" }, fan_types: [], scenarios: [], sliders: [], scripts: [], vault: [],
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("How to use Training", () => {
  it("a trainee sees the chatter sections only; the overview maps the four stages", async () => {
    as("trainee");
    renderWithProviders(<TrainingGuide section="overview" />);
    const nav = await screen.findByRole("navigation", { name: "Guide sections" });
    expect(within(nav).getByRole("button", { name: /Start practicing/ })).toBeInTheDocument();
    expect(within(nav).queryByRole("button", { name: /Your team/ })).toBeNull();
    expect(screen.getByRole("heading", { name: "How Training works" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /1\. Practise/ })).toBeInTheDocument();
  });

  it("a trainer sees every section; Next and the menu move between them", async () => {
    as("trainer");
    renderWithProviders(<TrainingGuide section="overview" />);
    const nav = await screen.findByRole("navigation", { name: "Guide sections" });
    expect(await within(nav).findByRole("button", { name: /Hire with a test link/ })).toBeInTheDocument();
    expect(within(nav).getAllByRole("button")).toHaveLength(SECTIONS.length);
    fireEvent.click(screen.getByRole("button", { name: /Next: Start practicing/ }));
    expect(replace).toHaveBeenCalledWith("/training?guide=start", { scroll: false });
    fireEvent.click(within(nav).getByRole("button", { name: /Your team/ }));
    expect(replace).toHaveBeenCalledWith("/training?guide=team", { scroll: false });
  });

  it("each picture's numbered marks match its steps, and Try it goes to the real place", async () => {
    as("owner");
    for (const sec of SECTIONS.filter((x) => x.steps)) {
      renderWithProviders(<TrainingGuide section={sec.id} />);
      expect(await screen.findByRole("heading", { name: sec.title })).toBeInTheDocument();
      const picture = screen.getByRole("img", { name: /^Picture:/ });
      const marks = within(picture).getAllByLabelText(/^Step \d+$/).map((m) => m.textContent);
      const steps = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
      expect(new Set(marks), sec.id).toEqual(new Set(steps.map((_, i) => String(i + 1))));
      if (sec.go) expect(screen.getByRole("link", { name: sec.go.label })).toHaveAttribute("href", sec.go.href);
      cleanup();
    }
  });

  it("an unknown section opens the first one; the last one ends on Start training", async () => {
    as("trainer");
    renderWithProviders(<TrainingGuide section="nope" />);
    expect(await screen.findByRole("heading", { name: "How Training works" })).toBeInTheDocument();
    cleanup();
    renderWithProviders(<TrainingGuide section="hiring" />);
    expect(await screen.findByRole("link", { name: "Start training" })).toHaveAttribute("href", "/training");
  });
});
