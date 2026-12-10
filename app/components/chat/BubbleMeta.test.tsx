import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { dispatchDeployNotice } from "@/lib/deployNotice";
import { failMsg, queueMsg } from "@/lib/threadCache";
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

describe("BubbleStatusRow queued send", () => {
  it("shows Waiting to send: no red, no Retry, can be deleted", () => {
    const discard = vi.fn();
    const msg = queueMsg([{ id: -1, _tempId: -1, _pending: true, text: "hi" } as OFMessage], -1)[0];
    render(<BubbleStatusRow msg={msg} side="right" scheduled={false} pending failed={false} onRetry={vi.fn()} onDiscard={discard} />);
    const label = screen.getByText("Waiting to send");
    expect(label.className).not.toMatch(/text-(err|warn)/);
    expect(screen.queryByText("sending…")).toBeNull();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Discard message" }));
    expect(discard).toHaveBeenCalledWith(-1);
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
