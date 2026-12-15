"use client";


import { usePathname, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";

import {
  activeTrackOf, INITIAL_TUTORIAL, tutorialReducer, tutorialStoreKey, type SavedProgress, type Track,
} from "./tutorialState";

export type { Track };
type Ev = "sent" | "fan-replied" | "ppv-sent" | "scored" | "drill-given" | "link-made";

export interface TutorialStep {
  target?: string;
  title: string;
  text: string;
  next: { click: true } | { on: Ev } | { gotIt: string };
  skipIfMissingMs?: number;
}

const T = (k: string) => `[data-tour='${k}']`;

export const TRACKS: Record<Track, TutorialStep[]> = {
  chatter: [
    { target: T("start-practice"), title: "Start a practice chat", text: "Press Start practice. You'll chat with a copy of a real fan. Nothing goes to OnlyFans.", next: { click: true } },
    { target: T("message"), title: "Say hi to him", text: "Type a message and press Send, like on OnlyFans.", next: { on: "sent" } },
    { target: "[aria-label='His mood']", title: "Watch his mood", text: "This shows how he feels. It changes after each of his replies. Wait for him to answer.", next: { on: "fan-replied" }, skipIfMissingMs: 4000 },
    { target: T("ppv"), title: "Sell him a set", text: "Press PPV to open your practice vault.", next: { click: true } },
    { target: "[role='dialog'][aria-modal='true']", title: "Pick, price, send", text: "Tap one or more pieces, type a price, then press Send PPV. He decides if he buys it.", next: { on: "ppv-sent" } },
    { target: T("hint"), title: "Stuck? Get a hint", text: "Press Hint any time for one tip on what to say next.", next: { gotIt: "Got it" }, skipIfMissingMs: 3000 },
    { target: T("end-score"), title: "Finish and get your score", text: "Keep chatting as long as you like. When you're done, press End and Score.", next: { click: true } },
    { target: T("report"), title: "Your score", text: "Your score and what you made. Scroll down to see where the chat turned, and a better reply to send next time.", next: { gotIt: "Done" } },
  ],
  team: [
    { target: T("team-name"), title: "Your chatters", text: "Everyone you train is here. Click a name later to see their chats and mistakes.", next: { gotIt: "Got it" } },
    { target: T("give-practice"), title: "Give them practice", text: "Press Give Practice to choose the fan they practise on next.", next: { click: true } },
    { target: "[role='dialog'][aria-modal='true']", title: "Pick a fan and send", text: "Choose what they should practise, then press Give Practice.", next: { on: "drill-given" } },
    { title: "Done", text: "It shows on top of their Practice screen the next time they open Training.", next: { gotIt: "Done" } },
  ],
  hiring: [
    { target: T("make-link"), title: "Make a test link", text: "Type a name for the link, then press Make Link.", next: { on: "link-made" } },
    { target: T("copy-link"), title: "Send it to applicants", text: "Press Copy Link and send it. Their scores appear here, best first.", next: { click: true } },
  ],
};


function load(key: string): SavedProgress {
  try {
    const v = JSON.parse(window.localStorage.getItem(key) || "{}");
    return v && typeof v === "object" ? v : {};
  } catch {
    return {};
  }
}
function save(key: string, v: SavedProgress) {
  try { window.localStorage.setItem(key, JSON.stringify(v)); } catch { }
}

const EVENT = "training-tutorial";
export function tutorialEvent(e: Ev) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(EVENT, { detail: e }));
}
const REPLAY = "training-tutorial-replay";
let lastStoreKey = tutorialStoreKey();
export function replayTutorial(track: Track, principalKey?: string | null) {
  const key = principalKey !== undefined ? tutorialStoreKey(principalKey) : lastStoreKey;
  const v = load(key);
  v[track] = 0;
  save(key, v);
  window.dispatchEvent(new CustomEvent(REPLAY, { detail: track }));
}

function trackFor(path: string, params: URLSearchParams, trainer: boolean): Track | null {
  if (!path.startsWith("/training")) return null;
  const tab = params.get("tab");
  if (trainer && tab === "team") return "team";
  if (trainer && tab === "hiring") return "hiring";
  if (params.get("guide") !== null || params.get("chatter") || params.get("shift") || params.get("review") !== null) return null;
  return "chatter";
}


const PAD = 0;
const GAP = 20;
const WIDTH = 320;

const CSS = `
.tut-edge { box-shadow: 0 0 0 3px #0a84ff, 0 0 18px 4px rgba(10,132,255,.55); }
.tut-pulse { animation: tut-pulse 1.4s ease-out infinite; }
@keyframes tut-pulse { 0% { box-shadow: 0 0 0 0 rgba(10,132,255,.75); } 100% { box-shadow: 0 0 0 22px rgba(10,132,255,0); } }
.tut-caret { position: absolute; width: 18px; height: 18px; background: #fff; transform: rotate(45deg); border-radius: 3px; }
.tut-caret-below { top: -8px; } .tut-caret-above { bottom: -8px; } .tut-caret-left { right: -8px; } .tut-caret-right { left: -8px; }
.tut-bob-up { animation: tut-bob-up 1.4s ease-in-out infinite; } .tut-bob-down { animation: tut-bob-down 1.4s ease-in-out infinite; }
.tut-bob-left { animation: tut-bob-left 1.4s ease-in-out infinite; } .tut-bob-right { animation: tut-bob-right 1.4s ease-in-out infinite; }
@keyframes tut-bob-up { 50% { transform: translateY(-6px); } } @keyframes tut-bob-down { 50% { transform: translateY(6px); } }
@keyframes tut-bob-left { 50% { transform: translateX(-6px); } } @keyframes tut-bob-right { 50% { transform: translateX(6px); } }
@media (prefers-reduced-motion: reduce) { .tut-pulse, [class*="tut-bob"] { animation: none; } }
`;

export function TrainingTutorial({ trainer, applicant = false, principalKey }: { trainer: boolean; applicant?: boolean; principalKey?: string | null }) {
  const path = usePathname() ?? "";
  const params = useSearchParams();
  const storeKey = tutorialStoreKey(principalKey);
  const here = applicant ? null : trackFor(path, new URLSearchParams(params?.toString() ?? ""), trainer);
  const [state, dispatch] = useReducer(tutorialReducer, INITIAL_TUTORIAL);

  useEffect(() => {
    lastStoreKey = storeKey;
    dispatch({ type: "load", saved: load(storeKey) });
    const onReplay = (e: Event) => {
      const track = (e as CustomEvent<Track>).detail;
      const cur = { ...load(storeKey), [track]: 0 };
      save(storeKey, cur);
      dispatch({ type: "replay", track, saved: cur });
    };
    window.addEventListener(REPLAY, onReplay);
    return () => window.removeEventListener(REPLAY, onReplay);
  }, [storeKey]);

  useEffect(() => {
    if (!state.loaded || !here) return;
    if (state.saved[here] === undefined) {
      save(storeKey, { ...state.saved, [here]: 0 });
    }
    dispatch({ type: "syncRoute", track: here });
  }, [state.loaded, state.saved, here, storeKey]);

  const active = activeTrackOf(state, here);
  const at = active ? state.saved[active] : undefined;
  const idx = typeof at === "number" ? at : -1;
  const steps = active ? TRACKS[active] : [];
  const step = idx >= 0 ? steps[idx] : undefined;

  const move = useCallback((to: number | "done") => {
    if (!active) return;
    const nextVal: number | "done" = to === "done" || to >= steps.length ? "done" : to;
    save(storeKey, { ...load(storeKey), [active]: nextVal });
    dispatch({ type: "move", track: active, to, length: steps.length });
  }, [active, steps.length, storeKey]);
  const advance = useCallback(() => move(idx + 1 >= steps.length ? "done" : idx + 1), [move, idx, steps.length]);

  useEffect(() => {
    if (!step || !("on" in step.next)) return;
    const want = step.next.on;
    const onEv = (e: Event) => { if ((e as CustomEvent<Ev>).detail === want) advance(); };
    window.addEventListener(EVENT, onEv);
    return () => window.removeEventListener(EVENT, onEv);
  }, [step, advance]);

  useEffect(() => {
    if (!step || !("click" in step.next) || !step.target) return;
    const sel = step.target;
    const onClick = (e: MouseEvent) => {
      const t = e.target as Element | null;
      if (t && t.closest(sel)) setTimeout(advance, 0);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [step, advance]);

  const [rect, setRect] = useState<DOMRect | null>(null);
  const tip = useRef<HTMLDivElement>(null);
  const [tipH, setTipH] = useState(0);
  const [radius, setRadius] = useState(12);
  useLayoutEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- no step: nothing to light
    if (!step) { setRect(null); return; }
    let first = true;
    const started = Date.now();
    const place = () => {
      const el = step.target ? document.querySelector(step.target) : null;
      const r = el?.getBoundingClientRect();
      const ok = r && r.width + r.height > 0 ? r : null;
      if (ok && el) {
        const rr = parseFloat(getComputedStyle(el).borderTopLeftRadius) || 0;
        setRadius(Math.min(rr, ok.height / 2, ok.width / 2));
      }
      if (ok && first && el && typeof (el as HTMLElement).scrollIntoView === "function") {
        (el as HTMLElement).scrollIntoView({ block: "nearest" });
        first = false;
      }
      if (!ok && step.target && step.skipIfMissingMs && Date.now() - started > step.skipIfMissingMs) { advance(); return; }
      setRect((old) => (old && ok && old.x === ok.x && old.y === ok.y && old.width === ok.width && old.height === ok.height ? old : ok));
      setTipH(tip.current?.offsetHeight ?? 0);
    };
    place();
    const t = setInterval(place, 250);
    window.addEventListener("resize", place);
    return () => { clearInterval(t); window.removeEventListener("resize", place); };
  }, [step, advance]);

  if (!step || typeof document === "undefined") return null;
  if (step.target && !rect) return null;

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const width = Math.min(WIDTH, vw - 16);
  const hole = rect && { left: rect.left - PAD, top: rect.top - PAD, width: rect.width + 2 * PAD, height: rect.height + 2 * PAD };
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));
  let pos: { left: number; top: number };
  let side: "below" | "above" | "left" | "right" | null = null;
  if (!hole) pos = { left: (vw - width) / 2, top: clamp((vh - tipH) / 2, 8, vh - tipH - 8) };
  else {
    const below = hole.top + hole.height + GAP;
    const above = hole.top - GAP - tipH;
    if (below + tipH <= vh - 8) { side = "below"; pos = { top: below, left: 0 }; }
    else if (above >= 8) { side = "above"; pos = { top: above, left: 0 }; }
    else {
      const leftOk = hole.left - GAP - width >= 8;
      side = leftOk ? "left" : "right";
      pos = { top: clamp(hole.top + hole.height / 2 - tipH / 2, 8, vh - tipH - 8),
              left: leftOk ? hole.left - GAP - width : clamp(hole.left + hole.width + GAP, 8, vw - width - 8) };
    }
    if (side === "below" || side === "above") pos.left = clamp(hole.left + hole.width / 2 - width / 2, 8, vw - width - 8);
  }
  const caret = hole && side && (side === "below" || side === "above"
    ? { left: clamp(hole.left + hole.width / 2 - pos.left - 9, 18, width - 36) }
    : { top: clamp(hole.top + hole.height / 2 - pos.top - 9, 18, Math.max(18, tipH - 36)) });
  const clip = hole
    ? `polygon(evenodd, 0 0, 100% 0, 100% 100%, 0 100%, 0 0, ${hole.left}px ${hole.top}px, ${hole.left + hole.width}px ${hole.top}px, ${hole.left + hole.width}px ${hole.top + hole.height}px, ${hole.left}px ${hole.top + hole.height}px, ${hole.left}px ${hole.top}px)`
    : undefined;
  const doing = !("gotIt" in step.next);
  const n = idx + 1;
  const bob = { below: "tut-bob-up", above: "tut-bob-down", left: "tut-bob-right", right: "tut-bob-left" };

  return createPortal(
    <>
      <style>{CSS}</style>
      <div aria-hidden data-tutorial-dim className={`fixed inset-0 z-[2000] ${hole ? "" : "bg-black/60"}`} style={{ clipPath: clip }} />
      {hole && (
        <>
          <div aria-hidden className="pointer-events-none fixed z-[2000] shadow-[0_0_0_9999px_rgba(0,0,0,0.6)]"
            style={{ ...hole, borderRadius: radius }} />
          <div aria-hidden className="pointer-events-none fixed z-[2001] tut-edge" style={{ ...hole, borderRadius: radius }} />
          {doing && <div aria-hidden className="pointer-events-none fixed z-[2001] tut-pulse" style={{ ...hole, borderRadius: radius }} />}
        </>
      )}
      <div ref={tip} role="dialog" aria-label="Tutorial" aria-live="polite"
        className={`fixed z-[2002] rounded-2xl bg-white p-5 text-[#1d1d1f] shadow-[0_12px_40px_rgba(0,0,0,0.35)] ${doing && side ? bob[side] : ""}`}
        style={{ width, ...pos }}>
        {caret && side && <span aria-hidden className={`tut-caret tut-caret-${side}`} style={caret} />}
        <p className="m-0 text-[12px] font-semibold text-[#0a84ff]">Step {n} of {steps.length}</p>
        <p className="m-0 mt-1 text-[17px] font-semibold leading-snug">{step.title}</p>
        <p className="m-0 mt-1.5 text-[15px] leading-snug text-[#3a3a3c]">{step.text}</p>
        <div className="mt-4 flex items-center justify-between gap-3">
          <button type="button" onClick={() => move("done")} className="text-[13px] text-[#6e6e73] hover:text-[#1d1d1f]">Skip tutorial</button>
          {"gotIt" in step.next
            ? <button type="button" onClick={advance} className="rounded-full bg-[#0a84ff] px-4 py-1.5 text-[14px] font-semibold text-white hover:bg-[#0071e3]">{step.next.gotIt}</button>
            : <span className="text-[13px] font-medium text-[#0a84ff]">{"click" in step.next ? "Press the glowing button" : step.next.on === "fan-replied" ? "Waiting for his reply…" : "Waiting for you…"}</span>}
        </div>
      </div>
    </>,
    document.body,
  );
}
