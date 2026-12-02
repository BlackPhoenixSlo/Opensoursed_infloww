import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { failMsg } from "@/lib/threadCache";
import type { OFMessage } from "@/lib/relay";
import { relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";
import { parseSendFailure } from "@/lib/sendFailure";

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

  it("an ordinary refusal keeps failed — retry", () => {
    row(failed({ detail: { message: "Cannot send message to this user" } }));
    expect(screen.getByRole("button", { name: /retry/ })).toBeTruthy();
    expect(screen.queryByText("Sending paused")).toBeNull();
  });
});

describe("BubbleStatusRow send failed while the app updates", () => {
  afterEach(() => { resetRelayUpdating(); vi.unstubAllGlobals(); });

  const gatewayFailed = (): OFMessage =>
    failMsg([{ id: -1, _tempId: -1, _pending: true, text: "hi" } as OFMessage], -1, { reason: "HTTP 502", updating: true })[0];

  it("banner up: says App updating, Retry stays manual", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    const retry = vi.fn();
    row(gatewayFailed(), retry);
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    fireEvent.click(screen.getByRole("button", { name: "App updating — retry soon" }));
    expect(retry).toHaveBeenCalledWith(-1);
    expect(screen.queryByText(/HTTP 502/)).toBeNull();
  });

  it("banner down: the plain failed label and reason", () => {
    row(gatewayFailed());
    expect(screen.getByRole("button", { name: "failed — retry" })).toBeTruthy();
    expect(screen.getByText(/HTTP 502/)).toBeTruthy();
  });
});
