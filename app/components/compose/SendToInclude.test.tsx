import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

import { fieldAction, initMassForm, type MassForm } from "./massMessageReducer";
import { IncludeExtras, SMART_LIST_ONLY } from "./SendToInclude";

afterEach(cleanup);

const setup = (over: Partial<MassForm> = {}, labelExtras = true) => {
  const dispatch = vi.fn();
  render(<IncludeExtras form={{ ...initMassForm("acc1"), ...over }} dispatch={dispatch} labelExtras={labelExtras} />);
  return dispatch;
};

const UNREAD = "Fans with unread messages (up to N)";
const HOURS = "Chatted with in the last N hrs";
const CAP = "Cap chatted-with to N fans";

describe("IncludeExtras", () => {
  it.each<[string, Partial<MassForm>, ReturnType<typeof fieldAction>]>([
    [UNREAD, {}, fieldAction("unreadLimit", "7")],
    [HOURS, {}, fieldAction("recentChatHours", "7")],
    [CAP, { recentChatHours: "3" }, fieldAction("recentChatLimit", "7")],
  ])("%s dispatches its field", (label, over, want) => {
    const dispatch = setup(over);
    fireEvent.change(screen.getByLabelText(label), { target: { value: "7" } });
    expect(dispatch).toHaveBeenCalledWith(want);
  });

  it.each([true, false])("rows carry the ExtraTag only when labelExtras=%s", (labelExtras) => {
    setup({}, labelExtras);
    for (const label of [UNREAD, HOURS, CAP]) {
      expect(screen.getByLabelText(label).closest(`[title="${EXTRA_LABEL}"]`) !== null).toBe(labelExtras);
    }
  });

  it("unread and cap drop everything from the first non-digit on", () => {
    const dispatch = setup({ recentChatHours: "3" });
    fireEvent.change(screen.getByLabelText(UNREAD), { target: { value: "1.5" } });
    expect(dispatch).toHaveBeenCalledWith(fieldAction("unreadLimit", "1"));
    fireEvent.change(screen.getByLabelText(CAP), { target: { value: "2.5" } });
    expect(dispatch).toHaveBeenCalledWith(fieldAction("recentChatLimit", "2"));
  });

  it.each<[string, Partial<MassForm>, boolean]>([
    ["blank hours", {}, true],
    ["0 hours", { recentChatHours: "0" }, true],
    ["3 hours", { recentChatHours: "3" }, false],
  ])("the cap is disabled until hours > 0: %s", (_n, over, disabled) => {
    setup(over);
    expect(screen.getByLabelText(CAP).hasAttribute("disabled")).toBe(disabled);
  });

  it("a Smart List include turns the additive extras off and says why", () => {
    setup({ smartInclude: new Set([1]), recentChatHours: "3" });
    for (const label of [UNREAD, HOURS, CAP]) expect(screen.getByLabelText(label)).toBeDisabled();
    expect(screen.getByText(SMART_LIST_ONLY)).toBeInTheDocument();
  });
});
