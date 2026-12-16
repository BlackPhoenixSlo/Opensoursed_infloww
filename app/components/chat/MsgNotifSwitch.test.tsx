import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { readMsgNotifOn } from "@/hooks/useMsgNotif";
import { MsgNotifSwitch } from "./MsgNotifSwitch";

beforeEach(() => { vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "0"); });

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("MsgNotifSwitch", () => {
  it("is on by default and remembers off per browser", () => {
    const { unmount } = render(<MsgNotifSwitch />);
    const sw = screen.getByRole("switch", { name: "Pop notifications" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(sw).toHaveTextContent("PopNotif");
    fireEvent.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "false");
    expect(window.localStorage.getItem("chatterly:msg-notif:v1")).toBe("0");
    unmount();
    render(<MsgNotifSwitch />);
    expect(screen.getByRole("switch", { name: "Pop notifications" })).toHaveAttribute("aria-checked", "false");
  });

  it("with the toggles in Settings, PopNotif reads on even if this browser switched it off", () => {
    window.localStorage.setItem("chatterly:msg-notif:v1", "0");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "");
    expect(readMsgNotifOn()).toBe(true);
    render(<MsgNotifSwitch />);
    expect(screen.getByRole("switch", { name: "Pop notifications" })).toHaveAttribute("aria-checked", "true");
  });
});
