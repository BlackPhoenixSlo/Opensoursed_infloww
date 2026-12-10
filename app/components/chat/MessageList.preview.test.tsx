import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));

import { renderWithProviders } from "@/test-utils";
import { MessageList } from "@/components/chat/MessageList";
import { baseProps, msg } from "./messageListTestHarness";

const FAN = 42;
const createdAt = "2026-06-04T12:34:00.000Z";
const last = msg({ id: 9, text: "you there?", fromUser: { id: FAN }, createdAt });

afterEach(() => cleanup());

describe("MessageList frame-1 preview", () => {
  it("empty cache: the row's last message paints under the loading skeletons, without the real bubble's id", () => {
    const { container, getByRole, getByText } = renderWithProviders(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading messages={[]} preview={last} />,
    );
    expect(getByText("you there?")).toBeInTheDocument();
    expect(container.querySelector('[data-preview-msg-id="9"]')).not.toBeNull();
    expect(container.querySelector("[data-msg-id]")).toBeNull();
    const status = getByRole("status", { name: "Loading messages" });
    expect(status.compareDocumentPosition(getByText("you there?")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("the real thread replaces it: one bubble, no preview, no skeletons", () => {
    const { container, rerender, queryByRole, getAllByText } = renderWithProviders(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading messages={[]} preview={last} />,
    );
    rerender(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading={false} fetchSettled hasRealHistory
                   messages={[msg({ id: 8, text: "hi", fromUser: { id: 555 }, createdAt }), last]} preview={last} />,
    );
    expect(getAllByText("you there?")).toHaveLength(1);
    expect(container.querySelector('[data-msg-id="9"]')).not.toBeNull();
    expect(container.querySelector("[data-preview-msg-id]")).toBeNull();
    expect(queryByRole("status", { name: "Loading messages" })).toBeNull();
  });

  it("no preview: the five skeletons as before", () => {
    const { getByRole, container } = renderWithProviders(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading messages={[]} preview={null} />,
    );
    expect(getByRole("status", { name: "Loading messages" }).children).toHaveLength(5);
    expect(container.querySelector("[data-preview-msg-id]")).toBeNull();
  });

  it("side comes from resolveSide like the real bubble: the owner's last message sits right", () => {
    const mine = msg({ id: 10, text: "on my way", fromUser: { id: 555 }, createdAt });
    const { container } = renderWithProviders(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading messages={[]} preview={mine} />,
    );
    const real = renderWithProviders(
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} isLoading={false} fetchSettled hasRealHistory messages={[mine]} />,
    );
    const side = (root: HTMLElement) => root.querySelector("[data-msg-avatar]")?.getAttribute("data-msg-avatar");
    expect([side(container), side(real.container)]).toEqual(["creator", "creator"]);
  });

  it("a page-0 head row is provisional like the preview: no real id, no actions, until the live page replaces it", () => {
    const props = {
      ...baseProps, fanId: FAN, ownerUserId: 555, isLoading: false, fetchSettled: true, hasRealHistory: true,
      onToggleLike: vi.fn(), onQuoteReply: vi.fn(), onTogglePin: vi.fn(),
    };
    const head = { ...last, _head: true as const };
    const { container, rerender } = renderWithProviders(<MessageList {...props} messages={[head]} />);
    expect(container.querySelector('[data-preview-msg-id="9"]')).not.toBeNull();
    expect(container.querySelector("[data-msg-id]")).toBeNull();
    expect(container.querySelector("button")).toBeNull();
    rerender(<MessageList {...props} messages={[last]} />);
    expect(container.querySelector('[data-msg-id="9"]')).not.toBeNull();
    expect(container.querySelector("button")).not.toBeNull();
  });
});
