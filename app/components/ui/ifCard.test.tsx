import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { IfCard, IfEditorHeader, IfModal } from "./infloww";

vi.mock("next/navigation", () => ({ usePathname: () => "/", useRouter: () => ({ push: vi.fn() }) }));

afterEach(cleanup);

describe("IfCard", () => {
  it("renders today's markup without the new props", () => {
    const { container } = render(<IfCard title="Plain" extra={<span>x</span>} data-k="1"><p>body</p></IfCard>);
    expect(container.innerHTML).toBe(
      '<section class="rounded-[12px] bg-bg-elev-1 px-6 pb-4 pt-5" data-k="1">'
      + '<div class="flex flex-wrap items-center justify-between gap-3">'
      + '<h2 class="flex items-center text-[16px] font-medium text-white [html[data-theme=light]_&amp;]:text-fg">Plain</h2><span>x</span></div>'
      + "<p>body</p></section>",
    );
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("uncontrolled: toggles, chevron rotates, summary only when closed", () => {
    const onToggle = vi.fn();
    render(<IfCard collapsible title="Send to" summary="All fans" onToggle={onToggle}><p>body</p></IfCard>);
    const head = screen.getByRole("button", { name: /Send to/ });
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByText("All fans")).toBeNull();
    expect(screen.getByText("body")).toBeVisible();
    fireEvent.click(head);
    expect(onToggle).toHaveBeenLastCalledWith(false);
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("All fans")).toHaveClass("max-sm:order-last", "max-sm:w-full");
    expect(screen.getByText("body")).not.toBeVisible();
    expect(head.querySelector("svg")).toHaveClass("-rotate-90");
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByText("All fans")).toBeNull();
  });

  it("defaultOpen false starts closed", () => {
    render(<IfCard collapsible defaultOpen={false} title="T" summary="S"><p>body</p></IfCard>);
    expect(screen.getByRole("button", { name: /T/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("S")).toBeInTheDocument();
  });

  it("controlled: follows open, reports toggles", () => {
    const onToggle = vi.fn();
    const { rerender } = render(<IfCard collapsible open title="T" summary="S" onToggle={onToggle}><p>body</p></IfCard>);
    const head = screen.getByRole("button", { name: /T/ });
    fireEvent.click(head);
    expect(onToggle).toHaveBeenCalledWith(false);
    expect(head).toHaveAttribute("aria-expanded", "true");
    rerender(<IfCard collapsible open={false} title="T" summary="S" onToggle={onToggle}><p>body</p></IfCard>);
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("S")).toBeInTheDocument();
  });
});

describe("IfCard disabled", () => {
  it("locks the body and extra but keeps the toggle working", () => {
    render(
      <IfCard collapsible disabled title="Send to" extra={<button type="button">Pick</button>}>
        <input aria-label="Body field" />
      </IfCard>,
    );
    const head = screen.getByRole("button", { name: /Send to/ });
    expect(head).toBeEnabled();
    expect(screen.getByRole("button", { name: "Pick" })).toBeDisabled();
    expect(screen.getByLabelText("Body field")).toBeDisabled();
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "true");
  });
});

describe("IfModal header + focus trap", () => {
  it("the header sits outside the scroll body; Tab skips a collapsed card's hidden controls", () => {
    render(
      <IfModal label="Edit" closable={false} onClose={() => {}} header={<button type="button">Publish</button>}>
        <IfCard collapsible defaultOpen={false} title="Message"><input aria-label="Hidden field" /></IfCard>
      </IfModal>,
    );
    const publish = screen.getByRole("button", { name: "Publish" });
    const head = screen.getByRole("button", { name: /Message/ });
    expect(publish.parentElement?.nextElementSibling).toContainElement(head);
    expect(publish.parentElement?.nextElementSibling).toHaveClass("overflow-y-auto");
    head.focus();
    expect(fireEvent.keyDown(head, { key: "Tab" })).toBe(false);
    expect(publish).toHaveFocus();
    expect(fireEvent.keyDown(publish, { key: "Tab", shiftKey: true })).toBe(false);
    expect(head).toHaveFocus();
  });
});

describe("IfEditorHeader", () => {
  it("Back, Save and Publish call their handlers; status, extra and error render", () => {
    const onBack = vi.fn();
    const save = vi.fn();
    const publish = vi.fn();
    render(
      <IfEditorHeader title="New message" onBack={onBack} status={<span>Active</span>} extra={<button>Turn off</button>}
        save={{ label: "Save draft", onClick: save }} publish={{ label: "Publish", onClick: publish }} error="Save failed" />,
    );
    expect(screen.getByRole("heading", { name: "New message" })).toBeInTheDocument();
    const back = screen.getByRole("button", { name: "Back" });
    expect(back).toHaveTextContent("Back");
    expect(back.querySelector("svg")).toBeTruthy();
    fireEvent.click(back);
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(onBack).toHaveBeenCalledOnce();
    expect(save).toHaveBeenCalledOnce();
    expect(publish).toHaveBeenCalledOnce();
    expect(screen.getByText("Active")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Turn off" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Save failed");
    expect(screen.getByRole("banner")).toHaveClass("max-sm:h-auto", "max-sm:flex-wrap");
  });

  it("disabled shows its reason, pending shows its label and blocks clicks", () => {
    const save = vi.fn();
    const publish = vi.fn();
    render(
      <IfEditorHeader title="T" onBack={() => {}}
        save={{ label: "Save", onClick: save, pending: true, pendingLabel: "Saving…" }}
        publish={{ label: "Publish", onClick: publish, disabled: true, disabledReason: "Add a message first" }} />,
    );
    const s = screen.getByRole("button", { name: "Saving…" });
    const p = screen.getByRole("button", { name: "Publish" });
    expect(s).toBeDisabled();
    expect(p).toBeDisabled();
    expect(p).toHaveAttribute("title", "Add a message first");
    fireEvent.click(s);
    fireEvent.click(p);
    expect(save).not.toHaveBeenCalled();
    expect(publish).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("title accepts a node (type dropdown)", () => {
    render(<IfEditorHeader title={<select aria-label="Type"><option>Welcome</option></select>} onBack={() => {}} />);
    expect(screen.getByRole("combobox", { name: "Type" })).toBeInTheDocument();
  });
});
