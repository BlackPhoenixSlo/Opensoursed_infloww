import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { MsgNotifSwitch } from "./MsgNotifSwitch";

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
});
