import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen } from "@testing-library/react";

import { renderWithProviders, settled } from "@/test-utils";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, isError: false, data: { accounts: [], watchers: [] } }),
  usePlatformAccounts: () => [],
}));

import { PrivacyMirrorFrame } from "./PrivacyMirrorFrame";

const SRC = "/privacy-mirror/pages/home/index.html";

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute("data-theme");
});

function mount() {
  renderWithProviders(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
  const frame = screen.getByTitle("Homepage: Home") as HTMLIFrameElement;
  const doc = frame.contentDocument!;
  if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
  doc.documentElement.className = "v10 light-mode";
  doc.documentElement.innerHTML = '<head></head><body class="light-mode"><header id="privacy-header">top</header></body>';
  Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
  act(() => { frame.dispatchEvent(new Event("load")); });
  return { frame, doc };
}

const themeOf = (doc: Document) => ({
  attr: doc.documentElement.getAttribute("data-theme"),
  dark: doc.documentElement.classList.contains("dark-mode"),
  light: doc.documentElement.classList.contains("light-mode"),
  body: doc.body.classList.contains("light-mode"),
});

describe("PrivacyMirrorFrame theme", () => {
  it("an app theme toggle re-keys the open frame both ways, same iframe and document, no reload", async () => {
    document.documentElement.setAttribute("data-theme", "dark");
    const { frame, doc } = mount();
    const header = doc.getElementById("privacy-header");
    expect(themeOf(doc)).toEqual({ attr: "dark", dark: true, light: false, body: false });

    await act(async () => { document.documentElement.setAttribute("data-theme", "light"); });
    await settled();
    expect(screen.getByTitle("Homepage: Home")).toBe(frame);
    expect(frame.contentDocument).toBe(doc);
    expect(doc.getElementById("privacy-header")).toBe(header);
    expect(themeOf(doc)).toEqual({ attr: "light", dark: false, light: true, body: true });

    await act(async () => { document.documentElement.setAttribute("data-theme", "dark"); });
    await settled();
    expect(frame.contentDocument).toBe(doc);
    expect(themeOf(doc)).toEqual({ attr: "dark", dark: true, light: false, body: false });
  });
});

describe("PrivacyMirrorFrame ready testid", () => {
  const ready = () => screen.queryByTestId("privacy-mirror-ready");

  function mountLoading(url: string) {
    renderWithProviders(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    const frame = screen.getByTitle("Homepage: Home") as HTMLIFrameElement;
    const doc = frame.contentDocument!;
    if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
    doc.documentElement.innerHTML = '<head></head><body class="light-mode">Pessoa</body>';
    Object.defineProperty(doc, "URL", { value: url, configurable: true });
    Object.defineProperty(doc, "readyState", { value: "loading", configurable: true });
    return { frame, doc };
  }

  function finishLoad(frame: HTMLIFrameElement, doc: Document) {
    Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
    act(() => { frame.dispatchEvent(new Event("load")); });
  }

  it("appears only once the frame document has loaded and been prepared", async () => {
    document.documentElement.setAttribute("data-theme", "dark");
    const { frame, doc } = mountLoading(`http://localhost${SRC}`);
    await settled();
    expect(ready()).toBeNull();

    finishLoad(frame, doc);
    await settled();
    expect(ready()).not.toBeNull();
    expect(doc.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("never marks the iframe's initial about:blank document ready", async () => {
    const { frame, doc } = mountLoading("about:blank");
    finishLoad(frame, doc);
    await settled();
    expect(ready()).toBeNull();
  });

  it("drops the marker when the page switches and only restores it after the new frame loads", async () => {
    const OTHER = "/privacy-mirror/pages/myprivacy/index.html";
    const { rerender } = renderWithProviders(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    const loadFrame = (title: string, url: string, state = "complete") => {
      const frame = screen.getByTitle(title) as HTMLIFrameElement;
      const doc = frame.contentDocument!;
      if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
      doc.documentElement.innerHTML = "<head></head><body></body>";
      Object.defineProperty(doc, "URL", { value: url, configurable: true });
      Object.defineProperty(doc, "readyState", { value: state, configurable: true });
      act(() => { frame.dispatchEvent(new Event("load")); });
    };
    loadFrame("Homepage: Home", `http://localhost${SRC}`);
    await settled();
    expect(ready()).not.toBeNull();

    rerender(<PrivacyMirrorFrame src={OTHER} title="Statements" />);
    await settled();
    expect(ready()).toBeNull();

    rerender(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    await settled();
    expect(ready()).toBeNull();
    loadFrame("Homepage: Home", `http://localhost${SRC}`, "loading");
    await settled();
    expect(ready()).toBeNull();
  });
});
