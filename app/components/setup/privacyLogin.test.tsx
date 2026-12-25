import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { dehydrate, onlineManager } from "@tanstack/react-query";
import type { ComponentProps } from "react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

import AccountsTable from "@/components/setup/AccountsTable";
import BrowserbaseLoginCard from "@/components/setup/BrowserbaseLoginCard";
import PrivacyPasteSessionCard from "@/components/setup/PrivacyPasteSessionCard";
import { parsePrivacyBlob, PRIVACY_T } from "@/components/setup/privacyLogin";
import { relay, RelayError } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

const SENTINEL = "eyJhbGciOiJIUzI1NiJ9.SENTINEL-tok-7f3a9c.c2ln";
const BLOB_OBJ = { accountId: "1234567", platform: "privacy", token: SENTINEL, user_agent: "UA/1" };
const BLOB = JSON.stringify(BLOB_OBJ, null, 2);
const OK = { ok: true, account_id: "1234567", platform: "privacy", name: "Pri" };

const rejectWith = (e: Error) => relayPost.mockImplementation(() => Promise.reject(e));

const FORM_ID = "privacy-paste-form";
const renderCard = (props: Partial<ComponentProps<typeof PrivacyPasteSessionCard>> = {}) =>
  renderWithProviders(
    <>
      <PrivacyPasteSessionCard formId={FORM_ID} {...props} />
      <button type="submit" form={FORM_ID}>Next</button>
    </>,
  );
const paste = (blob: string) => {
  fireEvent.change(screen.getByRole("textbox"), { target: { value: blob } });
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
};

beforeEach(() => {
  relayPost.mockReset();
});
afterEach(cleanup);

describe("parsePrivacyBlob", () => {
  const without = (k: keyof typeof BLOB_OBJ) => JSON.stringify({ ...BLOB_OBJ, [k]: undefined });
  it.each<[string, string, string | undefined, string]>([
    ["not JSON", "{nope", undefined, PRIVACY_T.notJson],
    ["a JSON array", "[]", undefined, PRIVACY_T.notJson],
    ["a JSON string", '"x"', undefined, PRIVACY_T.notJson],
    ["a Fansly blob", JSON.stringify({ ...BLOB_OBJ, platform: "fansly" }), undefined, PRIVACY_T.wrongPlatform],
    ["no platform", without("platform"), undefined, PRIVACY_T.wrongPlatform],
    ["no token", without("token"), undefined, PRIVACY_T.missing],
    ["no accountId", without("accountId"), undefined, PRIVACY_T.missing],
    ["no user_agent", without("user_agent"), undefined, PRIVACY_T.missing],
    ["blank token", JSON.stringify({ ...BLOB_OBJ, token: " " }), undefined, PRIVACY_T.missing],
    ["numeric accountId", JSON.stringify({ ...BLOB_OBJ, accountId: 1234567 }), undefined, PRIVACY_T.missing],
    ["a non-digit accountId", JSON.stringify({ ...BLOB_OBJ, accountId: "12a4567" }), undefined, PRIVACY_T.malformed],
    ["a padded accountId", JSON.stringify({ ...BLOB_OBJ, accountId: " 1234567" }), undefined, PRIVACY_T.malformed],
    ["a non-JWT token", JSON.stringify({ ...BLOB_OBJ, token: "opaque-token" }), undefined, PRIVACY_T.malformed],
    ["a four-part token", JSON.stringify({ ...BLOB_OBJ, token: `${SENTINEL}.x` }), undefined, PRIVACY_T.malformed],
    ["a token JSON would escape", JSON.stringify({ ...BLOB_OBJ, token: 'a.b"c.d' }), undefined, PRIVACY_T.malformed],
    ["another Creator on relink", BLOB, "7654321", PRIVACY_T.otherCreator],
  ])("refuses %s", (_name, raw, expected, text) => {
    const r = parsePrivacyBlob(raw, expected);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.text).toBe(text);
  });

  it.each([undefined, "", "1234567"])("keeps the blob unchanged (expected id %j)", (expected) => {
    expect(parsePrivacyBlob(BLOB, expected)).toEqual({ ok: true, blob: BLOB_OBJ });
  });
});

describe("privacy.com.br paste card", () => {
  it("posts the extension blob unchanged and reports the link", async () => {
    relayPost.mockResolvedValue(OK);
    const onLinked = vi.fn();
    renderCard({ onLinked });
    paste(BLOB);
    expect(await screen.findByText(/Connected privacy.com.br account 1234567 \(Pri\)/)).toBeInTheDocument();
    expect(relayPost.mock.calls).toEqual([["/admin/session/privacy", BLOB_OBJ, { cellAccountId: BLOB_OBJ.accountId }]]);
    expect(onLinked).toHaveBeenCalledWith("1234567");
  });

  it("adds the wizard's nickname beside the blob's fields", async () => {
    relayPost.mockResolvedValue(OK);
    renderCard({ initialNickname: "  Pri  " });
    paste(BLOB);
    await waitFor(() => expect(relayPost.mock.calls).toEqual([["/admin/session/privacy", { ...BLOB_OBJ, nickname: "Pri" }, { cellAccountId: BLOB_OBJ.accountId }]]));
  });

  it.each([
    ["malformed JSON", "{nope", PRIVACY_T.notJson],
    ["another Platform's blob", JSON.stringify({ ...BLOB_OBJ, platform: "fansly" }), PRIVACY_T.wrongPlatform],
    ["a blob missing its token", JSON.stringify({ ...BLOB_OBJ, token: undefined }), PRIVACY_T.missing],
  ])("refuses %s before any request", async (_name, blob, text) => {
    renderCard();
    paste(blob);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("on relink refuses another Creator's blob with no request", async () => {
    renderCard({ expectedAccountId: "7654321" });
    paste(BLOB);
    expect(await screen.findByText(PRIVACY_T.otherCreator)).toBeInTheDocument();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("on relink posts the expected Creator's blob", async () => {
    relayPost.mockResolvedValue(OK);
    renderCard({ expectedAccountId: "1234567" });
    paste(BLOB);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/session/privacy", BLOB_OBJ, { cellAccountId: BLOB_OBJ.accountId }));
  });

  it.each([
    [400, "this session signs in as privacy.com.br account 1, not 1234567"],
    [409, "1234567 is already a fansly Creator"],
  ])("a relay %i shows the relay's error copy", async (status, detail) => {
    rejectWith(new RelayError(status, { detail }));
    renderCard();
    paste(BLOB);
    const out = await screen.findByText((_, el) => el?.tagName === "PRE" && !!el.textContent?.startsWith(PRIVACY_T.failed));
    expect(out).toHaveTextContent(`${status} FAILED`);
    expect(out).toHaveTextContent(detail);
  });

  it("a refused Creator reads a plain sentence, not the refusal's code", async () => {
    rejectWith(new RelayError(409, { detail: { error: "purge_running", account_id: "1234567" } }));
    renderCard();
    paste(BLOB);
    expect(await screen.findByText(/still being deleted/)).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("purge_running");
  });

  it("a transport failure shows fixed copy, not a status", async () => {
    rejectWith(new TypeError("Failed to fetch"));
    renderCard();
    paste(BLOB);
    expect(await screen.findByText(PRIVACY_T.unreachable)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/undefined|null/);
  });

  it("posts while offline, so no paused mutation holding the blob is dehydrated", async () => {
    relayPost.mockResolvedValue(OK);
    onlineManager.setOnline(false);
    try {
      const { queryClient } = renderCard();
      paste(BLOB);
      await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/session/privacy", BLOB_OBJ, { cellAccountId: BLOB_OBJ.accountId }));
      expect(queryClient.getMutationCache().getAll().some((m) => m.state.isPaused)).toBe(false);
      expect(dehydrate(queryClient).mutations).toEqual([]);
    } finally {
      onlineManager.setOnline(true);
    }
  });
});

describe("privacy.com.br token never echoed", () => {
  const methods = ["log", "info", "warn", "error", "debug"] as const;
  let spies: Mock[];
  beforeEach(() => {
    spies = methods.map((m) => vi.spyOn(console, m).mockImplementation(() => {}) as unknown as Mock);
  });
  afterEach(() => vi.restoreAllMocks());

  const assertNoEcho = (container: HTMLElement) => {
    expect(container.innerHTML).not.toContain(SENTINEL);
    for (const spy of spies) expect(JSON.stringify(spy.mock.calls)).not.toContain(SENTINEL);
  };
  it.each([
    ["a relay error that quotes the token", () => rejectWith(new RelayError(400, { detail: `bad token ${SENTINEL}` })), undefined],
    ["a raw-string relay error", () => rejectWith(new RelayError(500, `boom ${SENTINEL}`)), undefined],
    ["an object relay error", () => rejectWith(new RelayError(502, { detail: { token: SENTINEL } })), undefined],
    ["a relink refusal", () => {}, "7654321"],
    ["a success", () => relayPost.mockResolvedValue(OK), undefined],
  ])("%s", async (_name, arrange, expected) => {
    arrange();
    const { container } = renderCard({ expectedAccountId: expected });
    paste(BLOB);
    await screen.findByText((_, el) => el?.tagName === "PRE");
    assertNoEcho(container);
  });

  it("an other-Platform blob's token is not echoed either", async () => {
    const { container } = renderCard();
    paste(JSON.stringify({ ...BLOB_OBJ, platform: "fansly" }));
    await screen.findByText(PRIVACY_T.wrongPlatform);
    assertNoEcho(container);
  });
});

describe("privacy.com.br browser card", () => {
  it("starts the Browserbase login with platform privacy", async () => {
    relayPost.mockResolvedValue({ id: "pj1", backend: "browserbase", state: "starting", message: "", error: null,
      account_id: null, session_file: null, proxy: "none", proxy_label: "", live_view_url: null, expires_at: 0 });
    const { container } = renderWithProviders(<BrowserbaseLoginCard platform="privacy" />);
    fireEvent.change(container.querySelector("#bb-privacy-email")!, { target: { value: "creator@example.com" } });
    fireEvent.change(container.querySelector("#bb-privacy-password")!, { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start",
      expect.objectContaining({ platform: "privacy", backend: "browserbase" }), expect.anything()));
  });
});

describe("Manage creators, an expired privacy.com.br session", () => {
  it("names privacy.com.br, not OnlyFans, in the dead-session copy and relinks at the privacy.com.br card", async () => {
    const dead = { id: "1234567", nickname: "Pri", platform: "privacy", has_session: true, is_active: true,
      session_dead_at: new Date().toISOString(), session_dead_reason: "session_expired" };
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts: [dead], active_account_id: null });
      if (path === "/health?all_accounts=1") return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
    const onLink = vi.fn();
    renderWithProviders(<AccountsTable onLink={onLink} />);
    expect(await screen.findByText("automations paused")).toHaveAttribute("title",
      "This account's privacy.com.br session is not working. Automations stay paused until it is re-captured in Manage creators.");

    fireEvent.click(screen.getByRole("button", { name: "Link creator account" }));
    expect(onLink).toHaveBeenLastCalledWith("privacy", "1234567");
  });
});
