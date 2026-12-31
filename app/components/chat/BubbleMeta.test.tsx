import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { relayNow, setRelayOffset } from "@/lib/ageClock";
import { dispatchDeployNotice } from "@/lib/deployNotice";
import { failMsg } from "@/lib/threadCache";
import type { OFMessage } from "@/lib/relay";
import { relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";
import { parseSendFailure, UNCERTAIN } from "@/lib/sendFailure";

import { BubbleStatusRow } from "./BubbleMeta";

afterEach(cleanup);

const failed = (body: unknown): OFMessage =>
  failMsg([{ id: -1, _tempId: -1, _pending: true, text: "hi" } as OFMessage], -1, parseSendFailure(body))[0];

const row = (msg: OFMessage, onRetry = vi.fn()) =>
  render(<BubbleStatusRow msg={msg} side="right" scheduled={false} pending={false} failed onRetry={onRetry} />);

describe("BubbleStatusRow failed send", () => {
  it("writes_paused keeps Retry available", () => {
    const retry = vi.fn();
    row(failed({ detail: { error: "writes_paused" } }), retry);
    fireEvent.click(screen.getByRole("button", { name: "Sending paused — retry" }));
    expect(retry).toHaveBeenCalledWith(-1);
  });

  it("an ambiguous send has no Retry button", () => {
    row(failed({ detail: { error: "op_uncertain" } }));
    expect(screen.getByText("not confirmed")).toBeVisible();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
  });

  it("an ordinary refusal keeps failed — retry", () => {
    row(failed({ detail: { message: "Cannot send message to this user" } }));
    expect(screen.getByRole("button", { name: /retry/ })).toBeTruthy();
    expect(screen.queryByText("Sending paused")).toBeNull();
  });
});

describe("BubbleStatusRow sending mark", () => {
  afterEach(() => { setRelayOffset(0); vi.useRealTimers(); });

  it.each([["fast", 10 * 60_000], ["slow", -10 * 60_000]])("turns slow after 3 s when the PC clock is %s", (_name, offset) => {
    vi.useFakeTimers();
    setRelayOffset(offset);
    const msg = { id: -1, _tempId: -1, _pending: true, text: "hi", createdAt: new Date(relayNow()).toISOString() } as OFMessage;
    render(<BubbleStatusRow msg={msg} side="right" scheduled={false} pending failed={false} onRetry={vi.fn()} />);
    expect(screen.getByRole("img", { name: "sending" })).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(3_100); });
    expect(screen.getByText("still sending…")).toBeInTheDocument();
  });
});

describe("BubbleStatusRow consent refusal", () => {
  const CONSENT = { detail: {
    error: "consent_required", message: "Consent not accepted", consent_retryable: true,
  } };

  it("offers accept consent & resend and passes the flag", () => {
    const retry = vi.fn();
    row(failed(CONSENT), retry);
    fireEvent.click(screen.getByRole("button", { name: /accept consent & resend/ }));
    expect(retry).toHaveBeenCalledWith(-1, { acceptConsent: true });
    expect(screen.getByRole("button", { name: "failed — retry" })).toBeTruthy();
  });

  it.each([
    { ...CONSENT.detail, consent_retryable: false },
    { message: CONSENT.detail.message },
    { message: "Cannot send message to this user" },
  ])("has no consent retry for %j", (detail) => {
    row(failed({ detail }));
    expect(screen.queryByRole("button", { name: /accept consent/ })).toBeNull();
  });

  it("gone once a consent resend failed too; plain retry stays", () => {
    row(failed({ detail: { ...CONSENT.detail, consent_retryable: false } }));
    expect(screen.queryByRole("button", { name: /accept consent/ })).toBeNull();
    expect(screen.getByRole("button", { name: "failed — retry" })).toBeTruthy();
  });
});

describe("BubbleStatusRow send failed while the app updates", () => {
  afterEach(() => { resetRelayUpdating(); vi.unstubAllGlobals(); });

  const gatewayFailed = (): OFMessage =>
    failMsg([{ id: -1, _tempId: -1, _pending: true, text: "hi" } as OFMessage], -1, { ...UNCERTAIN, updating: true })[0];

  it("banner up: delivery remains unconfirmed and Retry is absent", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    row(gatewayFailed());
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.getByText("not confirmed")).toBeVisible();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
    expect(screen.queryByText(/May have sent/)).toBeNull();
  });

  it("the collapsed notice and failed send share the updating state", () => {
    row(gatewayFailed());
    const now = Date.now();
    const until = now + 60_000;
    try {
      act(() => {
        dispatchDeployNotice({ type: "announce", until, expires: until + 600_000, now, total: 60_000 });
        dispatchDeployNotice({ type: "ok" });
      });
      expect(screen.queryByText(/May have sent/)).toBeNull();
    } finally {
      act(() => dispatchDeployNotice({ type: "expire", until }));
    }
  });

  it("banner down: check the chat before resending", () => {
    row(gatewayFailed());
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
    expect(screen.getByText(/May have sent/)).toBeVisible();
  });
});

describe("BubbleStatusRow sending", () => {
  afterEach(() => { vi.useRealTimers(); });
  const pending = (createdAt: string) => render(
    <BubbleStatusRow msg={{ id: -1, _tempId: -1, _pending: true, text: "hi", createdAt } as OFMessage}
                     side="right" scheduled={false} pending failed={false} onRetry={vi.fn()} />,
  );

  it("a fresh send shows a quiet mark, then still sending… once it passes 3 s", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-13T10:00:00Z"));
    pending(new Date().toISOString());
    expect(screen.getByRole("img", { name: "sending" })).toBeVisible();
    expect(screen.queryByText(/sending…/)).toBeNull();
    expect(document.querySelector(".text-warn")).toBeNull();
    act(() => { vi.advanceTimersByTime(2_999); });
    expect(screen.queryByText("still sending…")).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.getByText("still sending…")).toHaveClass("text-warn");
    expect(screen.queryByRole("img", { name: "sending" })).toBeNull();
  });

  it("a send already 3 s old says still sending… on first paint", () => {
    pending(new Date(Date.now() - 5_000).toISOString());
    expect(screen.getByText("still sending…")).toBeVisible();
  });
});
