import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

import { fieldAction, initMassForm, type MassForm } from "./massMessageReducer";
import { SendToExclude } from "./SendToExclude";

afterEach(cleanup);

const RECENT = /^Fans who were sent direct messages, automated messages or priority messages recently/;

const setup = (over: Partial<MassForm> = {}) => {
  const dispatch = vi.fn();
  render(<SendToExclude form={{ ...initMassForm("acc1"), ...over }} dispatch={dispatch} />);
  return dispatch;
};

describe("SendToExclude", () => {
  it("recently sent starts off with its day/hour inputs disabled", () => {
    setup();
    expect(screen.getByRole("checkbox", { name: RECENT })).not.toBeChecked();
    expect(screen.getByLabelText("Recently sent within N days")).toBeDisabled();
    expect(screen.getByLabelText("Recently sent within N hours")).toBeDisabled();
  });

  it("ticking recently sent dispatches recentSentOn", () => {
    const dispatch = setup();
    fireEvent.click(screen.getByRole("checkbox", { name: RECENT }));
    expect(dispatch).toHaveBeenCalledWith(fieldAction("recentSentOn", true));
  });

  it.each<[string, string, ReturnType<typeof fieldAction>]>([
    ["days", "1", fieldAction("recentSentDays", "1")],
    ["hours", "24", fieldAction("excludeRepliedHours", "24")],
    ["hours", "0", fieldAction("excludeRepliedHours", "0")],
    ["hours", "x", fieldAction("excludeRepliedHours", "")],
  ])("typing %s=%s stores the raw input", (unit, v, want) => {
    const dispatch = setup({ recentSentOn: true });
    fireEvent.change(screen.getByLabelText(`Recently sent within N ${unit}`), { target: { value: v } });
    expect(dispatch).toHaveBeenCalledWith(want);
  });

  it("shows days and hours as typed", () => {
    setup({ recentSentOn: true, recentSentDays: "0", excludeRepliedHours: "30" });
    expect(screen.getByLabelText("Recently sent within N days")).toHaveValue("0");
    expect(screen.getByLabelText("Recently sent within N hours")).toHaveValue("30");
  });

  it.each(["Fans who previously viewed attached media", "Fans with unread messages", "Creators"])(
    "%s renders disabled and not wired",
    (name) => {
      const dispatch = setup();
      const box = screen.getByRole("checkbox", { name: new RegExp(`^${name}$`) });
      expect(box).toBeDisabled();
      expect(box.closest("[title]")).toHaveAttribute("title", "not wired");
      fireEvent.click(box);
      expect(dispatch).not.toHaveBeenCalled();
    },
  );

  it.each<[string, string]>([["4", "4"], ["1..5", "1.5"], ["2.5.1", "2.51"]])(
    "messaged-me extra: typing %s dispatches %s", (v, want) => {
      const dispatch = setup();
      fireEvent.change(screen.getByLabelText("Fans who messaged me in the last N hrs"), { target: { value: v } });
      expect(dispatch).toHaveBeenCalledWith(fieldAction("excludeInboundHours", want));
    },
  );

  it.each([true, false])("messaged-me extra carries the ExtraTag only when labelExtras=%s", (labelExtras) => {
    render(<SendToExclude form={initMassForm("acc1")} dispatch={vi.fn()} labelExtras={labelExtras} />);
    const input = screen.getByLabelText("Fans who messaged me in the last N hrs");
    expect(input.closest(`[title="${EXTRA_LABEL}"]`) !== null).toBe(labelExtras);
  });
});
