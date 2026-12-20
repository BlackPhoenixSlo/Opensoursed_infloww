import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import Link from "next/link";

import { controlText, fanvueControl, type ControlId } from "@/lib/fanvueControls";
import type { ReadFailure } from "@/lib/fanvueReads";
import { useManagerControl } from "@/lib/useManagerControl";

const fetchSpy = vi.fn();
beforeEach(() => {
  fetchSpy.mockReset();
  vi.stubGlobal("fetch", fetchSpy);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function Probe({ id, refusal, onClick }: { id: ControlId; refusal?: ReadFailure; onClick?: () => void }) {
  const c = useManagerControl(id, { refusal });
  if (!c) return null;
  return <span><button type="button" onClick={onClick} {...c.props}>Go</button>{c.note}</span>;
}

describe("useManagerControl", () => {
  it("wired: carries its id and keeps the page's own handler", () => {
    const onClick = vi.fn();
    render(<Probe id="nav#/vault" onClick={onClick} />);
    const b = screen.getByRole("button", { name: "Go" });
    expect(b).toHaveAttribute("data-oi-control", "nav#/vault");
    expect(b).not.toHaveAttribute("aria-disabled");
    expect(b).not.toHaveAttribute("title");
    fireEvent.click(b);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  const GREYED: [string, ControlId, string][] = [
    ["Lacks", "nav#/drops", "platform_lacks:drops"],
    ["Not wired (write)", "/vault#delete", "not wired: read-only for now"],
    ["Not wired (relay)", "nav#/post/{postUuid}", "not wired: no Relay route yet: posts"],
  ];

  it.each(GREYED)("greyed %s: focusable, never disabled, code in data-oi-reason, plain words as title and description", (_k, id, reason) => {
    render(<Probe id={id} />);
    const b = screen.getByRole("button", { name: "Go" });
    const text = controlText(fanvueControl(id))!;
    expect(text).not.toMatch(/platform_lacks:|not wired:/);
    expect(b).toHaveAttribute("data-oi-control", id);
    expect(b).toHaveAttribute("aria-disabled", "true");
    expect(b).not.toBeDisabled();
    expect(b).toHaveAttribute("data-oi-reason", reason);
    expect(b).toHaveAttribute("title", text);
    expect(b).toHaveAccessibleDescription(text);
    b.focus();
    expect(b).toHaveFocus();
  });

  it("greyed: aria-describedby points at a node holding the plain reason", () => {
    render(<Probe id="nav#/drops" />);
    const ref = screen.getByRole("button", { name: "Go" }).getAttribute("aria-describedby");
    expect(document.getElementById(ref ?? "")).toHaveTextContent(controlText(fanvueControl("nav#/drops"))!);
  });

  it.each([
    ["click", (el: HTMLElement) => fireEvent.click(el)],
    ["Enter", (el: HTMLElement) => fireEvent.keyDown(el, { key: "Enter" })],
    ["Space", (el: HTMLElement) => fireEvent.keyDown(el, { key: " " })],
  ])("greyed %s shows the note and nothing else", (_k, act_) => {
    vi.useFakeTimers();
    const onClick = vi.fn();
    render(<Probe id="nav#/drops" onClick={onClick} />);
    const b = screen.getByRole("button", { name: "Go" });
    expect(screen.queryByRole("status")).toBeNull();
    expect(act_(b)).toBe(false);
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    expect(onClick).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(5000); });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("greyed link: a click does not navigate", () => {
    function Drops() {
      const c = useManagerControl("nav#/drops");
      return c && <Link href="/fanvue-manager/drops" {...c.props}>Drops</Link>;
    }
    render(<Drops />);
    expect(fireEvent.click(screen.getByText("Drops"))).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("denied: greyed with the role reason, code role_denied", () => {
    function Denied() {
      const c = useManagerControl("nav#/vault", { denied: "Your role can't send messages." });
      return c && <span><button type="button" {...c.props}>Go</button>{c.note}</span>;
    }
    render(<Denied />);
    const b = screen.getByRole("button", { name: "Go" });
    expect(b).toHaveAttribute("aria-disabled", "true");
    expect(b).toHaveAttribute("data-oi-reason", "role_denied");
    expect(b).toHaveAttribute("title", "Your role can't send messages.");
  });

  it("greyed text field is read-only", () => {
    function Field() {
      const c = useManagerControl("/messages?chat={chatUuid}#ppv-price", { field: true });
      return c && <input aria-label="Message" {...c.props} />;
    }
    render(<Field />);
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveAttribute("readonly");
  });

  it("greyed select: arrow keys and mouse-down are blocked and open the note; Tab still moves focus", () => {
    function Pick() {
      const c = useManagerControl("/messages?chat={chatUuid}#ppv-price");
      return c && <span><select aria-label="Price" defaultValue="a" {...c.props}><option value="a">A</option><option value="b">B</option></select>{c.note}</span>;
    }
    render(<Pick />);
    const sel = screen.getByRole("combobox", { name: "Price" });
    expect(fireEvent.keyDown(sel, { key: "Tab" })).toBe(true);
    expect(screen.queryByRole("status")).toBeNull();
    expect(fireEvent.keyDown(sel, { key: "ArrowDown" })).toBe(false);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
    sel.blur();
    const seen = vi.fn();
    document.addEventListener("mousedown", seen);
    try {
      expect(fireEvent.mouseDown(sel)).toBe(false);
      expect(seen).toHaveBeenCalledTimes(1);
    } finally {
      document.removeEventListener("mousedown", seen);
    }
    expect(sel).toHaveFocus();
    expect(sel).toHaveValue("a");
  });

  it("greyed select: a value changed anyway (AT, direct set) is put back and opens the note", () => {
    const onChange = vi.fn();
    function Pick() {
      const c = useManagerControl("/messages?chat={chatUuid}#ppv-price");
      return c && <span><select aria-label="Price" defaultValue="a" onChange={onChange} {...c.props}><option value="a">A</option><option value="b">B</option></select>{c.note}</span>;
    }
    render(<Pick />);
    const sel = screen.getByRole("combobox", { name: "Price" });
    fireEvent.change(sel, { target: { value: "b" } });
    expect(sel).toHaveValue("a");
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
  });

  it("greyed text field: a changed value is put back", () => {
    function Field() {
      const c = useManagerControl("/messages?chat={chatUuid}#ppv-price", { field: true });
      return c && <input aria-label="Message" defaultValue="hi" {...c.props} />;
    }
    render(<Field />);
    const field = screen.getByRole("textbox", { name: "Message" });
    fireEvent.change(field, { target: { value: "typed" } });
    expect(field).toHaveValue("hi");
  });

  it.each([
    ["Cmd+C", { key: "c", metaKey: true }, true],
    ["Ctrl+C", { key: "c", ctrlKey: true }, true],
    ["Alt+ArrowLeft", { key: "ArrowLeft", altKey: true }, true],
    ["Ctrl+Enter", { key: "Enter", ctrlKey: true }, false],
    ["Cmd+Space", { key: " ", metaKey: true }, false],
  ])("greyed: %s passes=%s", (_k, init, passes) => {
    render(<Probe id="nav#/drops" />);
    const b = screen.getByRole("button", { name: "Go" });
    expect(fireEvent.keyDown(b, init)).toBe(passes);
    expect(screen.queryByRole("status") === null).toBe(passes);
  });

  it("greyed text field: a typed key is blocked at keydown and opens the note", () => {
    function Field() {
      const c = useManagerControl("/messages?chat={chatUuid}#ppv-price", { field: true });
      return c && <span><input aria-label="Message" {...c.props} />{c.note}</span>;
    }
    render(<Field />);
    const box = screen.getByRole("textbox", { name: "Message" });
    expect(fireEvent.keyDown(box, { key: "h" })).toBe(false);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
  });

  it("greyed checkbox: a click never reaches the page's own onChange", () => {
    const onChange = vi.fn();
    function Box() {
      const c = useManagerControl("/vault#delete");
      return c && <input type="checkbox" aria-label="Delete" onChange={onChange} {...c.props} />;
    }
    render(<Box />);
    const box = screen.getByRole("checkbox", { name: "Delete" });
    fireEvent.click(box);
    expect(onChange).not.toHaveBeenCalled();
    expect(box).not.toBeChecked();
  });

  it.each([
    ["wired", "nav#/vault", undefined, false],
    ["greyed", "nav#/drops", undefined, true],
    ["wired, read refused", "nav#/vault", { kind: "lacks", reason: "platform_lacks:vault_hash" }, true],
    ["wired, read not built", "nav#/vault", { kind: "not_wired", reason: "not_built:vault_media" }, true],
    ["wired, read failed", "nav#/vault", { kind: "error" }, false],
  ] as [string, ControlId, ReadFailure | undefined, boolean][])("%s: greyed is %s", (_k, id, refusal, want) => {
    expect(renderHook(() => useManagerControl(id, { refusal })).result.current?.greyed).toBe(want);
  });

  it("hidden: returns null and renders nothing", () => {
    expect(renderHook(() => useManagerControl("nav#/feed")).result.current).toBeNull();
    const { container } = render(<Probe id="nav#/settings/manager" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("unknown id throws", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => renderHook(() => useManagerControl("nav#/nope" as ControlId))).toThrow(/nav#\/nope/);
  });

  describe("runtime refusal", () => {
    const lacks: ReadFailure = { kind: "lacks", reason: "platform_lacks:vault_hash" };

    it("a wired control whose read was refused renders greyed with the refusal text", () => {
      render(<Probe id="nav#/vault" refusal={lacks} />);
      const b = screen.getByRole("button", { name: "Go" });
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b).toHaveAttribute("data-oi-reason", "platform_lacks:vault_hash");
      expect(b).toHaveAttribute("title", "Fanvue's official API doesn't offer this");
      expect(b).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    });

    it("a wired control whose read is not built yet renders greyed Not wired", () => {
      render(<Probe id="nav#/vault" refusal={{ kind: "not_wired", reason: "not_built:vault_media" }} />);
      const b = screen.getByRole("button", { name: "Go" });
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b).toHaveAttribute("data-oi-reason", "not wired: not_built:vault_media");
      expect(b).toHaveAttribute("title", "Not built yet");
    });

    it.each([
      ["relink", { kind: "relink" }],
      ["error", { kind: "error" }],
      ["none", undefined],
    ] as [string, ReadFailure | undefined][])("%s leaves a wired control wired", (_k, refusal) => {
      render(<Probe id="nav#/vault" refusal={refusal} />);
      expect(screen.getByRole("button", { name: "Go" })).not.toHaveAttribute("aria-disabled");
    });

    it("does not change greyed or hidden rows", () => {
      render(<Probe id="/vault#delete" refusal={lacks} />);
      expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute("data-oi-reason", "not wired: read-only for now");
      expect(renderHook(() => useManagerControl("nav#/feed", { refusal: lacks })).result.current).toBeNull();
    });
  });
});
