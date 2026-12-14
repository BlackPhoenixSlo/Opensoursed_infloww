import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let search = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/training",
  useSearchParams: () => new URLSearchParams(search),
}));

import { replayTutorial, TRACKS, TrainingTutorial, tutorialEvent } from "@/components/training/Tutorial";

const STORE = "trainingTutorial";
const box = { x: 100, y: 100, left: 100, top: 100, width: 120, height: 40, right: 220, bottom: 140, toJSON: () => ({}) } as DOMRect;

function lit(tour: string, attrs: Record<string, string> = {}) {
  const el = document.createElement("button");
  el.setAttribute("data-tour", tour);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.getBoundingClientRect = () => box;
  document.body.appendChild(el);
  return el;
}
const stored = () => JSON.parse(window.localStorage.getItem(STORE) || "{}");

beforeEach(() => { window.localStorage.clear(); search = ""; vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { cleanup(); document.body.innerHTML = ""; vi.useRealTimers(); });

describe("Training tutorial", () => {
  it("starts on the Practice screen the first time and waits for Start practice to be pressed", async () => {
    const btn = lit("start-practice");
    render(<TrainingTutorial trainer={false} />);
    expect(await screen.findByRole("dialog", { name: "Tutorial" })).toHaveTextContent("Start a practice chat");
    expect(screen.getByText("Press the glowing button")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Next|Got it/ })).toBeNull();
    await act(async () => { fireEvent.click(btn); await vi.advanceTimersByTimeAsync(10); });
    expect(stored().chatter).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(screen.queryByRole("dialog", { name: "Tutorial" })).toBeNull();
  });

  it("a chat step moves on only on the chat's event", async () => {
    window.localStorage.setItem(STORE, JSON.stringify({ chatter: 1 }));
    search = "session=5";
    lit("message");
    render(<TrainingTutorial trainer={false} />);
    expect(await screen.findByRole("dialog", { name: "Tutorial" })).toHaveTextContent("Say hi to him");
    await act(async () => { tutorialEvent("fan-replied"); });
    expect(stored().chatter).toBe(1);
    await act(async () => { tutorialEvent("sent"); });
    expect(stored().chatter).toBe(2);
  });

  it("the mood step is skipped when the meter is not on screen", async () => {
    window.localStorage.setItem(STORE, JSON.stringify({ chatter: 2 }));
    search = "session=5";
    render(<TrainingTutorial trainer={false} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(4600); });
    expect(stored().chatter).toBe(3);
  });

  it("Got it steps have a button; the last one finishes the track; Skip ends it any time", async () => {
    const last = TRACKS.chatter.length - 1;
    window.localStorage.setItem(STORE, JSON.stringify({ chatter: last }));
    search = "session=5";
    lit("report");
    render(<TrainingTutorial trainer={false} />);
    fireEvent.click(await screen.findByRole("button", { name: "Done" }));
    expect(stored().chatter).toBe("done");
    cleanup();
    window.localStorage.setItem(STORE, JSON.stringify({ chatter: 0 }));
    search = "";
    lit("start-practice");
    render(<TrainingTutorial trainer={false} />);
    fireEvent.click(await screen.findByRole("button", { name: "Skip tutorial" }));
    expect(stored().chatter).toBe("done");
    expect(screen.queryByRole("dialog", { name: "Tutorial" })).toBeNull();
  });

  it("a finished track stays finished; Show me how starts it again", async () => {
    window.localStorage.setItem(STORE, JSON.stringify({ chatter: "done" }));
    lit("start-practice");
    render(<TrainingTutorial trainer={false} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(screen.queryByRole("dialog", { name: "Tutorial" })).toBeNull();
    await act(async () => { replayTutorial("chatter"); });
    expect(await screen.findByRole("dialog", { name: "Tutorial" })).toHaveTextContent("Start a practice chat");
  });

  it("trainers get the Team and Hiring tracks on those tabs; trainees never do", async () => {
    search = "tab=team";
    lit("team-name");
    render(<TrainingTutorial trainer />);
    expect(await screen.findByRole("dialog", { name: "Tutorial" })).toHaveTextContent("Your chatters");
    cleanup();
    search = "tab=hiring";
    lit("make-link");
    render(<TrainingTutorial trainer />);
    expect(await screen.findByRole("dialog", { name: "Tutorial" })).toHaveTextContent("Make a test link");
    await act(async () => { tutorialEvent("link-made"); });
    expect(stored().hiring).toBe(1);
    cleanup();
    window.localStorage.clear();
    search = "tab=team";
    render(<TrainingTutorial trainer={false} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(stored().team).toBeUndefined();
  });

  it("the public hiring test never shows it", async () => {
    lit("start-practice");
    render(<TrainingTutorial trainer={false} applicant />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(screen.queryByRole("dialog", { name: "Tutorial" })).toBeNull();
  });
});
