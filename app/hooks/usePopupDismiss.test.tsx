import { useRef, useState } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

let mockPathname = "/growth/messages";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import { useFanListMenu } from "@/components/chat/useFanListMenu";
import { usePopover } from "@/components/chat/ComposerToolbar";
import { ScriptHoverPreview } from "@/components/chat/ScriptsPopoverPreview";
import { DateRangePill } from "@/components/home/ReportsControls";
import DateRangePicker from "@/components/stats/DateRangePicker";
import { IfDateInput, ifDatePopoverMod } from "@/components/ui/ifDateInput";
import { IfModal, useModalFocus } from "@/components/ui/ifModal";
import { IfSelect } from "@/components/ui/ifSelect";
import { InfoTip } from "@/components/ui/InfoTip";
import { MENU_PANEL, Menu, useOutsideClose } from "@/components/ui/Menu";
import { OfRichTextEditor } from "@/components/ui/OfRichTextEditor";
import { POPUP_Z, usePopupDismiss } from "@/hooks/usePopupDismiss";

const OPTS_A = [
  { value: "a1", label: "Alpha 1" },
  { value: "a2", label: "Alpha 2" },
  { value: "a3", label: "Alpha 3" },
];
const OPTS_B = [
  { value: "b1", label: "Beta 1" },
  { value: "b2", label: "Beta 2" },
];

beforeAll(async () => { await ifDatePopoverMod.preload(); });
beforeEach(() => {
  mockPathname = "/growth/messages";
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function SelectBox({ label, id, disabled, searchable }: {
  label: string; id?: string; disabled?: boolean; searchable?: boolean;
}) {
  const [v, setV] = useState("a1");
  return (
    <IfSelect
      id={id}
      aria-label={label}
      value={v}
      options={OPTS_A}
      onChange={setV}
      disabled={disabled}
      searchable={searchable}
    />
  );
}

describe("popup core: outside close & mutual exclusion", () => {
  it("clicking popup B closes popup A, and clicking A's own trigger closes A without reopening", async () => {
    render(
      <>
        <SelectBox label="First" />
        <SelectBox label="Second" />
      </>,
    );
    const first = screen.getByRole("combobox", { name: "First" });
    const second = screen.getByRole("combobox", { name: "Second" });

    await userEvent.click(first);
    expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();

    await userEvent.click(second);
    expect(screen.queryByRole("listbox", { name: "First" })).toBeNull();
    expect(screen.getByRole("listbox", { name: "Second" })).toBeInTheDocument();

    await userEvent.click(second);
    expect(screen.queryByRole("listbox", { name: "Second" })).toBeNull();
  });

  it("closes on capture-phase pointerdown even when target stops pointerdown propagation or touch fires without mousedown", () => {
    render(
      <>
        <SelectBox label="First" />
        <button
          type="button"
          onPointerDown={(e) => e.stopPropagation()}
        >
          Stopper
        </button>
      </>,
    );
    const first = screen.getByRole("combobox", { name: "First" });
    fireEvent.click(first);
    expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("button", { name: "Stopper" }), { pointerType: "touch" });
    expect(screen.queryByRole("listbox", { name: "First" })).toBeNull();
  });

  it("Addendum A: clicking OfRichTextEditor toolbar (pointerdown preventDefault) closes open useOutsideClose popup", () => {
    render(
      <>
        <SelectBox label="First" />
        <OfRichTextEditor value="" onChange={() => {}} aria-label="Body" />
      </>,
    );
    fireEvent.click(screen.getByRole("combobox", { name: "First" }));
    expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();

    const bold = screen.getByRole("button", { name: "Bold" });
    fireEvent.pointerDown(bold);
    expect(screen.queryByRole("listbox", { name: "First" })).toBeNull();
  });

  it("Addendum A: clicking ScriptHoverPreview (native bubble pointerdown stopPropagation) closes open usePopupDismiss popup", () => {
    function Harness() {
      const [open, setOpen] = useState(true);
      const ref = useRef<HTMLDivElement>(null);
      const previewRef = useRef<HTMLDivElement>(null);
      usePopupDismiss(ref, open, () => setOpen(false));
      return (
        <>
          <div ref={ref}>
            <button type="button" onClick={() => setOpen(true)}>Menu</button>
            {open && <div role="menu">Items</div>}
          </div>
          <ScriptHoverPreview
            preview={{
              anchor: { top: 20, bottom: 40, left: 20, right: 120 },
              row: {
                pick: {
                  source: "local",
                  title: "Hi",
                  text: "Hello fan",
                  displayText: "Hello fan",
                  mediaCount: 0,
                  price: 0,
                  lockedText: false,
                  isWelcome: false,
                  media: [],
                  previews: [],
                  taggedUsers: [],
                },
                reply: null,
                sequence: null,
              },
            }}
            accountId={null}
            fanSent={undefined}
            now={0}
            previewRef={previewRef}
            onKeepOpen={() => {}}
            onLeave={() => {}}
            onOpenMedia={() => {}}
          />
        </>
      );
    }
    render(<QueryClientProvider client={new QueryClient()}><Harness /></QueryClientProvider>);
    expect(screen.getByRole("menu")).toBeInTheDocument();
    fireEvent.pointerDown(screen.getByTestId("script-hover-preview"));
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("Addendum E: keyboard-opening sibling popup closes non-nested popup, but nested child keeps parent open", async () => {
    render(
      <>
        <SelectBox label="First" />
        <SelectBox label="Second" />
        <DateRangePicker from="2026-11-01" to="2026-11-07" preset="7d" onChange={() => {}} hours />
      </>,
    );
    const first = screen.getByRole("combobox", { name: "First" });
    const second = screen.getByRole("combobox", { name: "Second" });
    first.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();

    second.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.queryByRole("listbox", { name: "First" })).toBeNull();
    expect(screen.getByRole("listbox", { name: "Second" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Date range/i }));
    expect(screen.queryByRole("listbox", { name: "Second" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Date range" })).toBeInTheDocument();

    const fromHour = screen.getByRole("combobox", { name: "From hour" });
    fromHour.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("listbox", { name: "From hour" })).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Date range" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("option", { name: "3 AM" }));
    expect(screen.queryByRole("listbox", { name: "From hour" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Date range" })).toBeInTheDocument();
  });

  it("shared hook powers usePopupDismiss, useOutsideClose, useFanListMenu, usePopover, and ReportsControls", () => {
    function AllWrappers() {
      const [mOpen, setMOpen] = useState(false);
      const mRef = useRef<HTMLDivElement>(null);
      usePopupDismiss(mRef, mOpen, () => setMOpen(false));

      const o = useOutsideClose();
      const f = useFanListMenu<HTMLDivElement>();
      const p = usePopover();

      return (
        <>
          <div ref={mRef}>
            <button type="button" onClick={() => setMOpen((v) => !v)}>M</button>
            {mOpen && <div data-testid="panel-m">m</div>}
          </div>
          <div ref={o.ref}>
            <button type="button" onClick={() => o.setOpen((v) => !v)}>O</button>
            {o.open && <div data-testid="panel-o">o</div>}
          </div>
          <div ref={f.ref}>
            <button type="button" {...f.triggerProps}>F</button>
            {f.open && <div data-testid="panel-f">f</div>}
          </div>
          <div ref={p.rootRef}>
            <button type="button" onClick={() => p.setOpen((v) => !v)}>P</button>
            {p.open && <div data-testid="panel-p">p</div>}
          </div>
          <DateRangePill from="2026-11-01" to="2026-11-07" preset="7d" reportTz="UTC" onChange={() => {}} onPreset={() => {}} />
        </>
      );
    }
    render(<AllWrappers />);
    fireEvent.click(screen.getByRole("button", { name: "M" }));
    expect(screen.getByTestId("panel-m")).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("button", { name: "O" }));
    fireEvent.click(screen.getByRole("button", { name: "O" }));
    expect(screen.queryByTestId("panel-m")).toBeNull();
    expect(screen.getByTestId("panel-o")).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("button", { name: "F" }));
    fireEvent.click(screen.getByRole("button", { name: "F" }));
    expect(screen.queryByTestId("panel-o")).toBeNull();
    expect(screen.getByTestId("panel-f")).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("button", { name: "P" }));
    fireEvent.click(screen.getByRole("button", { name: "P" }));
    expect(screen.queryByTestId("panel-f")).toBeNull();
    expect(screen.getByTestId("panel-p")).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("button", { name: "Date range" }));
    fireEvent.click(screen.getByRole("button", { name: "Date range" }));
    expect(screen.queryByTestId("panel-p")).toBeNull();
    expect(screen.getByRole("group", { name: "Date presets" })).toBeInTheDocument();
  });
});

describe("popup core: Escape LIFO stack and modal integration", () => {
  it("Escape closes IfSelect inside IfModal without closing the modal, restores focus, then second Escape closes modal", async () => {
    const onClose = vi.fn();
    render(
      <IfModal title="Create token" onClose={onClose}>
        <SelectBox label="Scope" />
      </IfModal>,
    );
    const trigger = screen.getByRole("combobox", { name: "Scope" });
    await userEvent.click(trigger);
    expect(screen.getByRole("listbox", { name: "Scope" })).toBeInTheDocument();

    const ev = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    fireEvent(document, ev);
    expect(ev.defaultPrevented).toBe(true);
    expect(screen.queryByRole("listbox", { name: "Scope" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    expect(trigger).toHaveFocus();

    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Escape from a field inside a popup that unmounts puts focus back on its trigger, not <body>", async () => {
    function SearchPopup() {
      const ref = useRef<HTMLDivElement>(null);
      const [open, setOpen] = useState(false);
      usePopupDismiss(ref, open, () => setOpen(false));
      return (
        <div ref={ref}>
          <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>Emoji picker</button>
          {open && <input aria-label="Search emoji" autoFocus />}
        </div>
      );
    }
    render(<SearchPopup />);
    await userEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
    expect(screen.getByRole("textbox", { name: "Search emoji" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("textbox", { name: "Search emoji" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Emoji picker" })).toHaveFocus());
  });

  it("Escape puts focus back on the toolbar button that opened the menu, not the first popup button", async () => {
    function Toolbar() {
      const ref = useRef<HTMLDivElement>(null);
      const [menu, setMenu] = useState<"size" | "color" | null>(null);
      usePopupDismiss(ref, menu !== null, () => setMenu(null));
      return (
        <div ref={ref} role="toolbar">
          <button type="button" aria-haspopup="menu" aria-expanded={menu === "size"} onClick={() => setMenu("size")}>Text size</button>
          <button type="button" aria-haspopup="menu" aria-expanded={menu === "color"} onClick={() => setMenu("color")}>Text color</button>
          {menu && <button type="button">Red</button>}
        </div>
      );
    }
    render(<Toolbar />);
    screen.getByRole("button", { name: "Text color" }).focus();
    await userEvent.keyboard("{Enter}");
    screen.getByRole("button", { name: "Red" }).focus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Red" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Text color" })).toHaveFocus());
  });

  it("Escape from a panel-only root returns focus to the opener outside it", async () => {
    function PanelOnly() {
      const ref = useRef<HTMLDivElement>(null);
      const [open, setOpen] = useState(false);
      usePopupDismiss(ref, open, () => setOpen(false));
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Add shift</button>
          {open && <div ref={ref}><input aria-label="Shift start" autoFocus /></div>}
        </>
      );
    }
    render(<PanelOnly />);
    await userEvent.click(screen.getByRole("button", { name: "Add shift" }));
    expect(screen.getByRole("textbox", { name: "Shift start" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("textbox", { name: "Shift start" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add shift" })).toHaveFocus());
  });

  it("Escape does not steal focus that the close moved elsewhere", async () => {
    function Elsewhere() {
      const ref = useRef<HTMLDivElement>(null);
      const otherRef = useRef<HTMLInputElement>(null);
      const [open, setOpen] = useState(false);
      usePopupDismiss(ref, open, () => {
        setOpen(false);
        otherRef.current?.focus();
      });
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Open</button>
          <input ref={otherRef} aria-label="Other" />
          {open && <div ref={ref}><button type="button">Inside</button></div>}
        </>
      );
    }
    render(<Elsewhere />);
    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    screen.getByRole("button", { name: "Inside" }).focus();
    await userEvent.keyboard("{Escape}");
    await new Promise((r) => setTimeout(r, 10));
    expect(screen.getByRole("textbox", { name: "Other" })).toHaveFocus();
  });

  it("Escape closes IfDatePopover inside IfModal without closing the modal", async () => {
    const onClose = vi.fn();
    render(
      <IfModal title="Schedule" onClose={onClose}>
        <IfDateInput aria-label="Start" type="date" value="2026-11-10" onChange={() => {}} />
      </IfModal>,
    );
    fireEvent.click(screen.getByLabelText("Start"));
    expect(await screen.findByRole("dialog", { name: "Choose date" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Choose date" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Escape skips listeners when event.defaultPrevented is already true", () => {
    const stopFirst = (e: KeyboardEvent) => {
      if (e.key === "Escape") e.preventDefault();
    };
    document.addEventListener("keydown", stopFirst, true);
    try {
      render(
        <>
          <SelectBox label="First" />
          <InfoTip text="Helpful tip" />
        </>,
      );
      fireEvent.click(screen.getByRole("combobox", { name: "First" }));
      fireEvent.click(screen.getByRole("img", { name: "Helpful tip" }));
      expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();
      expect(screen.getByRole("tooltip")).toBeInTheDocument();

      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.getByRole("listbox", { name: "First" })).toBeInTheDocument();
      expect(screen.getByRole("tooltip")).toBeInTheDocument();
    } finally {
      document.removeEventListener("keydown", stopFirst, true);
    }
  });

  it("Escape closes modal on top without closing popup behind it", () => {
    const onModalClose = vi.fn();
    function Harness() {
      const [showModal, setShowModal] = useState(false);
      return (
        <>
          <SelectBox label="Behind" />
          <button type="button" onClick={() => setShowModal(true)}>Open modal</button>
          {showModal && <IfModal title="Overlay" onClose={() => { onModalClose(); setShowModal(false); }}><p>Body</p></IfModal>}
        </>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("combobox", { name: "Behind" }));
    fireEvent.click(screen.getByRole("button", { name: "Open modal" }));
    expect(screen.getByRole("dialog", { name: "Overlay" })).toBeInTheDocument();
    expect(screen.getByRole("listbox", { name: "Behind" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onModalClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog", { name: "Overlay" })).toBeNull();
    expect(screen.getByRole("listbox", { name: "Behind" })).toBeInTheDocument();
  });

  it("pointerdown inside a modal above an open popup keeps the popup open; outside pointerdown closes it once the modal is gone", () => {
    function Harness() {
      const [showModal, setShowModal] = useState(false);
      return (
        <>
          <SelectBox label="Behind" />
          <button type="button" onClick={() => setShowModal(true)}>Open modal</button>
          <button type="button">Elsewhere</button>
          {showModal && (
            <IfModal title="Overlay" onClose={() => setShowModal(false)}>
              <input aria-label="Modal field" />
              <button type="button" onClick={() => setShowModal(false)}>Done</button>
            </IfModal>
          )}
        </>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("combobox", { name: "Behind" }));
    fireEvent.click(screen.getByRole("button", { name: "Open modal" }));
    expect(screen.getByRole("listbox", { name: "Behind" })).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("textbox", { name: "Modal field" }));
    fireEvent.mouseDown(screen.getByRole("textbox", { name: "Modal field" }));
    expect(screen.getByRole("listbox", { name: "Behind" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog", { name: "Overlay" })).toBeNull();
    fireEvent.pointerDown(screen.getByRole("button", { name: "Elsewhere" }));
    expect(screen.queryByRole("listbox", { name: "Behind" })).toBeNull();
  });

  it("pointerdown in a sibling modal on top keeps a popup inside the lower modal open; a tap elsewhere in its own modal closes it", () => {
    function Harness() {
      const [showB, setShowB] = useState(false);
      return (
        <>
          <IfModal title="Modal A" onClose={() => {}}>
            <SelectBox label="In A" />
            <button type="button" onClick={() => setShowB(true)}>Open B</button>
            <button type="button">A elsewhere</button>
          </IfModal>
          {showB && (
            <IfModal title="Modal B" onClose={() => setShowB(false)}>
              <input aria-label="B field" />
              <button type="button" onClick={() => setShowB(false)}>Close B</button>
            </IfModal>
          )}
        </>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("combobox", { name: "In A" }));
    fireEvent.click(screen.getByRole("button", { name: "Open B" }));
    expect(screen.getByRole("listbox", { name: "In A" })).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("textbox", { name: "B field" }));
    expect(screen.getByRole("listbox", { name: "In A" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close B" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "A elsewhere" }));
    expect(screen.queryByRole("listbox", { name: "In A" })).toBeNull();
  });

  it("pointerdown inside a slide-over layer outside the modal root still closes an open popup", () => {
    function SlideOver() {
      const ref = useRef<HTMLDivElement>(null);
      useModalFocus(ref, () => {});
      return (
        <div ref={ref} role="dialog" aria-modal="true" aria-label="Fan drawer" tabIndex={-1}>
          <input aria-label="Drawer field" />
        </div>
      );
    }
    function Harness() {
      const [showSheet, setShowSheet] = useState(false);
      return (
        <>
          <SelectBox label="Header" />
          <button type="button" onClick={() => setShowSheet(true)}>Open sheet</button>
          {showSheet && <SlideOver />}
        </>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("combobox", { name: "Header" }));
    fireEvent.click(screen.getByRole("button", { name: "Open sheet" }));
    expect(screen.getByRole("listbox", { name: "Header" })).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole("textbox", { name: "Drawer field" }));
    expect(screen.queryByRole("listbox", { name: "Header" })).toBeNull();
  });

  it("a second Escape right after closing a modal closes the popup behind it", () => {
    function Harness() {
      const [showModal, setShowModal] = useState(false);
      return (
        <>
          <SelectBox label="Behind" />
          <button type="button" onClick={() => setShowModal(true)}>Open modal</button>
          {showModal && <IfModal title="Overlay" onClose={() => setShowModal(false)}><p>Body</p></IfModal>}
        </>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("combobox", { name: "Behind" }));
    fireEvent.click(screen.getByRole("button", { name: "Open modal" }));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Overlay" })).toBeNull();
    expect(screen.getByRole("listbox", { name: "Behind" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("listbox", { name: "Behind" })).toBeNull();
  });

  it("IfModal portals out of a stacking-context wrapper (TopBar) to document.body", () => {
    render(
      <div data-testid="topbar-wrap" className="sticky top-0 z-30">
        <IfModal title="Create" onClose={() => {}}><p>Inside</p></IfModal>
      </div>,
    );
    const dialog = screen.getByRole("dialog", { name: "Create" });
    expect(screen.getByTestId("topbar-wrap")).not.toContainElement(dialog);
    expect(document.body).toContainElement(dialog);
  });
});

describe("popup core: Listbox portal, placement, scroll, disabled, route, label", () => {
  it("portals to document.body at z-[70], flips up near bottom, clamps right edge with 8px margin, sets maxWidth & minWidth", () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    const spy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("role") === "combobox") {
        return { top: 760, bottom: 792, left: 280, right: 382, width: 102, height: 32, x: 280, y: 760, toJSON: () => ({}) } as DOMRect;
      }
      if (this.getAttribute("data-side")) {
        return { top: 0, bottom: 200, left: 0, right: 200, width: 200, height: 200, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      const { container } = render(<SelectBox label="Edge" />);
      fireEvent.click(screen.getByRole("combobox", { name: "Edge" }));
      const list = screen.getByRole("listbox", { name: "Edge" });
      const panel = list.parentElement!;
      expect(container).not.toContainElement(panel);
      expect(panel.parentElement).toBe(document.body);
      expect(panel).toHaveClass("fixed", POPUP_Z);
      expect(panel).toHaveAttribute("data-side", "top");
      expect(parseFloat(panel.style.left)).toBe(182);
      expect(parseFloat(panel.style.left) + 200).toBeLessThanOrEqual(390 - 8);
      expect(panel.style.minWidth).toBe("102px");
      expect(panel.style.maxWidth).toBe("calc(100vw - 16px)");
      expect(parseFloat(panel.style.maxHeight)).toBeLessThanOrEqual(760 - 8);

      Object.defineProperty(window, "innerWidth", { value: 500, configurable: true });
      fireEvent(window, new Event("resize"));
      expect(parseFloat(panel.style.left)).toBe(280);
    } finally {
      spy.mockRestore();
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });

  it("closes on ancestor scroll but stays open when scrolling its own listbox or an unrelated scroller", () => {
    render(
      <div data-testid="scroller">
        <SelectBox label="Scrollable" />
        <div data-testid="sibling-thread" />
      </div>,
    );
    fireEvent.click(screen.getByRole("combobox", { name: "Scrollable" }));
    const list = screen.getByRole("listbox", { name: "Scrollable" });

    fireEvent.scroll(list);
    expect(screen.getByRole("listbox", { name: "Scrollable" })).toBeInTheDocument();

    fireEvent.scroll(screen.getByTestId("sibling-thread"));
    expect(screen.getByRole("listbox", { name: "Scrollable" })).toBeInTheDocument();

    fireEvent.scroll(screen.getByTestId("scroller"));
    expect(screen.queryByRole("listbox", { name: "Scrollable" })).toBeNull();
  });

  it("closes when disabled becomes true and when pathname changes", () => {
    const { rerender } = render(<SelectBox label="Live" disabled={false} />);
    fireEvent.click(screen.getByRole("combobox", { name: "Live" }));
    expect(screen.getByRole("listbox", { name: "Live" })).toBeInTheDocument();

    rerender(<SelectBox label="Live" disabled />);
    expect(screen.queryByRole("listbox", { name: "Live" })).toBeNull();

    rerender(<SelectBox label="Live" disabled={false} />);
    fireEvent.click(screen.getByRole("combobox", { name: "Live" }));
    expect(screen.getByRole("listbox", { name: "Live" })).toBeInTheDocument();

    mockPathname = "/settings/employees";
    rerender(<SelectBox label="Live" disabled={false} />);
    expect(screen.queryByRole("listbox", { name: "Live" })).toBeNull();
  });

  it("wrapped <label> and <label htmlFor>: picking option or clicking label does not close-then-reopen", async () => {
    function LabelHarness() {
      const [v1, setV1] = useState("a1");
      const [v2, setV2] = useState("b1");
      return (
        <>
          <label>
            Wrapped status
            <IfSelect aria-label="Wrapped" value={v1} options={OPTS_A} onChange={setV1} />
          </label>
          <label htmlFor="for-select">Linked role</label>
          <IfSelect id="for-select" value={v2} options={OPTS_B} onChange={setV2} />
        </>
      );
    }
    render(<LabelHarness />);

    await userEvent.click(screen.getByText("Wrapped status"));
    expect(screen.getByRole("listbox", { name: "Wrapped" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("option", { name: "Alpha 2" }));
    expect(screen.queryByRole("listbox", { name: "Wrapped" })).toBeNull();
    expect(screen.getByRole("combobox", { name: "Wrapped" })).toHaveTextContent("Alpha 2");

    await userEvent.click(screen.getByText("Wrapped status"));
    expect(screen.getByRole("listbox", { name: "Wrapped" })).toBeInTheDocument();
    await userEvent.click(screen.getByText("Wrapped status"));
    expect(screen.queryByRole("listbox", { name: "Wrapped" })).toBeNull();

    await userEvent.click(screen.getByText("Linked role"));
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    await userEvent.click(screen.getByText("Linked role"));
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("Menu position='fixed' portals to document.body at z-[70], MENU_PANEL uses z-40", () => {
    expect(MENU_PANEL).toContain("z-40");
    expect(MENU_PANEL).not.toContain("z-10");
    const onPick = vi.fn();
    const { container } = render(
      <Menu label="Actions" position="fixed" items={[{ label: "Edit", onClick: onPick }]} />,
    );
    const btn = screen.getByRole("button", { name: "Actions" });
    fireEvent.click(btn);
    const menu = screen.getByRole("menu");
    expect(container).not.toContainElement(menu);
    expect(menu.parentElement).toBe(document.body);
    expect(menu).toHaveClass("fixed", POPUP_Z);

    fireEvent.pointerDown(screen.getByRole("menuitem", { name: "Edit" }));
    expect(screen.getByRole("menu")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "Edit" }));
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("closes open popups on window blur into an external iframe, keeping popups that contain that iframe open", () => {
    function IframeHarness() {
      const [outerOpen, setOuterOpen] = useState(true);
      const [innerOpen, setInnerOpen] = useState(true);
      const outerRef = useRef<HTMLDivElement>(null);
      const innerRef = useRef<HTMLDivElement>(null);
      usePopupDismiss(outerRef, outerOpen, () => setOuterOpen(false), { exclusive: false });
      usePopupDismiss(innerRef, innerOpen, () => setInnerOpen(false), { exclusive: false });
      return (
        <>
          <div ref={outerRef}>
            {outerOpen && <div data-testid="outer-popup">outer</div>}
          </div>
          <div ref={innerRef}>
            {innerOpen && (
              <div data-testid="inner-popup">
                <iframe title="Inside" data-testid="inside-iframe" />
              </div>
            )}
          </div>
          <iframe title="OF Manager" data-testid="external-iframe" />
        </>
      );
    }
    render(<IframeHarness />);
    expect(screen.getByTestId("outer-popup")).toBeInTheDocument();
    expect(screen.getByTestId("inner-popup")).toBeInTheDocument();

    const insideIframe = screen.getByTestId("inside-iframe");
    vi.spyOn(document, "activeElement", "get").mockReturnValue(insideIframe);
    fireEvent(window, new Event("blur"));
    expect(screen.queryByTestId("outer-popup")).toBeNull();
    expect(screen.getByTestId("inner-popup")).toBeInTheDocument();

    const externalIframe = screen.getByTestId("external-iframe");
    vi.spyOn(document, "activeElement", "get").mockReturnValue(externalIframe);
    fireEvent(window, new Event("blur"));
    expect(screen.queryByTestId("inner-popup")).toBeNull();
  });
});
