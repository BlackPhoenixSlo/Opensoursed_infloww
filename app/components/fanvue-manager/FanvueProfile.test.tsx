import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import { controlReason, controlText, fanvueControl, type ControlId } from "@/lib/fanvueControls";
import { fixtureFanvueReads, type FixtureOverrides } from "@/lib/fanvueFixtures";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => ({ fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false }) }));

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [A] } }),
  useActiveAccounts: () => [A],
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";


let overrides: FixtureOverrides = {};
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (spied) return spied as unknown as FanvueReads;
  const base = fixtureFanvueReads(overrides);
  spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

let ai: ReturnType<typeof aiFixtureFetch>;
beforeEach(() => {
  overrides = {};
  spied = null;
  ai = aiFixtureFetch();
  vi.stubGlobal("fetch", vi.fn(ai.fetch));
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  expect(ai.calls).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
});

async function openRoute(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const creator = u.searchParams.get("creator");
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(creator ? { creator } : {}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const root = () => screen.getByTestId("fanvue-manager");
const reasonOf = (id: ControlId) => controlReason(fanvueControl(id))!;
const rowValue = (label: string) => within(root()).getByText(label, { selector: "dt" }).nextElementSibling as HTMLElement;

function expectGreyed(el: HTMLElement, id: ControlId) {
  const reason = reasonOf(id);
  expect(el).toHaveAttribute("data-oi-control", id);
  expect(el).toHaveAttribute("aria-disabled", "true");
  expect(el).toHaveAttribute("data-oi-reason", reason);
  expect(el).toHaveAttribute("title", controlText(fanvueControl(id)));
  expect(el).toHaveAccessibleDescription(controlText(fanvueControl(id))!);
  expect(el).not.toBeDisabled();
}

const PAGES = [
  { name: "profile", url: "/fanvue-manager/profile", body: "Display name", failed: "Couldn't load the profile." },
  { name: "profile info", url: "/fanvue-manager/myprofile/edit/profile-info", body: "Display name", failed: "Couldn't load the profile." },
  { name: "account info", url: "/fanvue-manager/settings/account/info", body: "Display name", failed: "Couldn't load the account." },
] as const;

describe("Profile family: every read state", () => {
  it.each(PAGES)("$name: a skeleton while /users/me loads", async ({ url }) => {
    overrides = { me: "loading" };
    await openRoute(url);
    await waitFor(() => expect(root().querySelector("section [data-loading]")).toBeInTheDocument());
    expect(screen.queryByText("Serena Holt")).toBeNull();
    expect(screen.queryByText("@serenaholt")).toBeNull();
  });

  it.each(PAGES)("$name: an empty /users/me shows dashes, not an empty line", async ({ url }) => {
    overrides = { me: "empty" };
    await openRoute(url);
    expect((await screen.findAllByText("–")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Serena Holt")).toBeNull();
  });

  it.each(PAGES)("$name: a failed read shows the error; Retry refetches with no refresh", async ({ url, failed }) => {
    overrides = { me: "error" };
    await openRoute(url);
    expect(await screen.findByText(failed)).toBeInTheDocument();
    const before = reads().me.mock.calls.length;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().me.mock.calls.length).toBeGreaterThan(before));
    for (const call of reads().me.mock.calls) expect(call).toEqual([]);
  });

  it.each(PAGES)("$name: a 501 lack shows the refusal verbatim, greyed", async ({ url }) => {
    overrides = { me: { lacks: "profile_settings" } };
    await openRoute(url);
    const lacks = await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:profile_settings"] > p' });
    expect(lacks.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:profile_settings");
  });

  it.each(PAGES)("$name: a 502 reauth replaces the body with the relink panel", async ({ url }) => {
    overrides = { me: "relink" };
    await openRoute(url);
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage creators" })).toHaveAttribute("href", "/creators");
  });

  it.each(PAGES)("$name: reads /users/me once on mount, with no refresh and no other read", async ({ url }) => {
    await openRoute(url);
    await screen.findAllByText("@serenaholt");
    expect(reads().me.mock.calls).toEqual([[]]);
    for (const [name, fn] of Object.entries(reads())) if (name !== "me") expect(fn, name).not.toHaveBeenCalled();
  });
});

describe("Profile page", () => {
  it("shows the creator's identity from /users/me and an Edit profile link keeping the creator", async () => {
    await openRoute("/fanvue-manager/profile?creator=fv-a");
    expect(await screen.findByRole("heading", { name: "Serena Holt" })).toBeInTheDocument();
    expect(within(root()).getAllByText("@serenaholt").length).toBeGreaterThan(0);
    expect(screen.getByText("Beach girl, coffee addict, gym most mornings. New sets every week and customs open in DMs.")).toBeInTheDocument();
    expect(within(root()).getByText("Subscribers", { selector: "dt" }).nextElementSibling).toHaveTextContent("12");
    expect(within(root()).getByText("Subscription price", { selector: "dt" }).nextElementSibling).toHaveTextContent("$9.99");
    const imgs = root().querySelectorAll("section img");
    expect(imgs.length).toBeGreaterThanOrEqual(2);
    for (const img of imgs) expect(img.getAttribute("src")).toMatch(/^\/img\?/);
    const edit = screen.getByRole("link", { name: "Edit profile" });
    expect(edit).toHaveAttribute("href", "/fanvue-manager/myprofile/edit?creator=fv-a");
    expect(edit).toHaveAttribute("data-oi-control", "nav#/myprofile/edit");
  });

  it("Posts and Media tabs are greyed Not wired, the drops card and verified badge greyed Lacks", async () => {
    await openRoute("/fanvue-manager/profile");
    await screen.findByRole("heading", { name: "Serena Holt" });
    const posts = screen.getByRole("tab", { name: "Posts" });
    expectGreyed(posts, "/{username}#posts");
    expect(posts).toHaveAccessibleDescription("Not built yet");
    expectGreyed(screen.getByRole("tab", { name: "Media" }), "/{username}#media");
    const drops = screen.getByRole("button", { name: "Drops" });
    expectGreyed(drops, "/{username}#drops");
    expect(drops).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    expectGreyed(screen.getByRole("button", { name: "Verified badge" }), "/{username}#verified");
    await userEvent.click(posts);
    expect(await screen.findByRole("status")).toHaveTextContent("Not built yet");
    expect(nav.push).not.toHaveBeenCalled();
    expect(nav.replace).not.toHaveBeenCalled();
    expect(posts).toHaveAttribute("aria-selected", "false");
  });

  it("greyed tabs and drops stay while /users/me fails", async () => {
    overrides = { me: "error" };
    await openRoute("/fanvue-manager/profile");
    await screen.findByText("Couldn't load the profile.");
    expectGreyed(screen.getByRole("tab", { name: "Posts" }), "/{username}#posts");
    expectGreyed(screen.getByRole("button", { name: "Drops" }), "/{username}#drops");
  });
});

describe("Profile info and account info", () => {
  it("profile info: /users/me fields read-only, Location and Website greyed Lacks, Save greyed Not wired, back to Edit profile", async () => {
    await openRoute("/fanvue-manager/myprofile/edit/profile-info?creator=fv-a");
    await screen.findByText("Display name", { selector: "dt" });
    expect(rowValue("Display name")).toHaveTextContent("Serena Holt");
    expect(rowValue("Handle")).toHaveTextContent("@serenaholt");
    expect(rowValue("About")).toHaveTextContent("Beach girl, coffee addict, gym most mornings. New sets every week and customs open in DMs.");
    expect(rowValue("Avatar").querySelector("img")?.getAttribute("src")).toMatch(/^\/img\?/);
    const location = screen.getByRole("textbox", { name: "Location" });
    expectGreyed(location, "/myprofile/edit/profile-info#location");
    expect(location).toHaveAttribute("readonly");
    expect(location).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    expectGreyed(screen.getByRole("textbox", { name: "Website" }), "/myprofile/edit/profile-info#website");
    const save = screen.getByRole("button", { name: "Save" });
    expectGreyed(save, "/myprofile/edit/profile-info#save");
    expect(save).toHaveAccessibleDescription("Read-only for now");
    await userEvent.type(location, "x");
    expect(location).toHaveValue("");
    expect(screen.getByRole("link", { name: "← Edit profile" })).toHaveAttribute("href", "/fanvue-manager/myprofile/edit?creator=fv-a");
  });

  it("account info: /users/me fields read-only, the three Lacks toggles greyed, Save greyed Not wired, back to Settings", async () => {
    await openRoute("/fanvue-manager/settings/account/info");
    await screen.findByText("Display name", { selector: "dt" });
    expect(rowValue("Display name")).toHaveTextContent("Serena Holt");
    expect(rowValue("Handle")).toHaveTextContent("@serenaholt");
    expect(rowValue("Account type")).toHaveTextContent("Creator");
    expect(rowValue("Subscription price")).toHaveTextContent("$9.99");
    for (const [name, id, reason] of [
      ["Online status", "/settings/account/info#online-status", "platform_lacks:online_visibility"],
      ["Tips", "/settings/account/info#tips", "platform_lacks:tips_toggle"],
      ["Earning", "/settings/account/info#earning", "platform_lacks:can_earn"],
    ] as const) {
      const el = screen.getByRole("checkbox", { name });
      expectGreyed(el, id);
      expect(el).toHaveAttribute("aria-checked", "mixed");
      expect(el).toHaveAttribute("data-oi-reason", reason);
    }
    expect(screen.queryByRole("textbox")).toBeNull();
    expectGreyed(screen.getByRole("button", { name: "Save" }), "/settings/account/info#save");
    expect(screen.getByRole("link", { name: "← Settings" })).toHaveAttribute("href", "/fanvue-manager/settings");
  });

  it.each([
    ["loading", "/myprofile/edit/profile-info", "textbox", "Location"],
    ["error", "/myprofile/edit/profile-info", "textbox", "Website"],
    ["loading", "/settings/account/info", "checkbox", "Tips"],
    ["error", "/settings/account/info", "checkbox", "Earning"],
  ] as const)("Lacks rows stay while /users/me is %s (%s)", async (state, path, role, name) => {
    overrides = { me: state };
    await openRoute(`/fanvue-manager${path}`);
    expect(await screen.findByRole(role, { name })).toHaveAttribute("aria-disabled", "true");
    expect(screen.queryByText("Display name", { selector: "dt" })).toBeNull();
  });

  it("every control on the three pages carries a Control-table id", async () => {
    for (const { url } of PAGES) {
      await openRoute(url);
      await screen.findAllByText("@serenaholt");
      for (const el of root().querySelectorAll("button, a, input, [role=tab]")) {
        expect(el.closest("[data-oi-control]"), el.outerHTML.slice(0, 80)).not.toBeNull();
      }
      cleanup();
    }
  });
});

