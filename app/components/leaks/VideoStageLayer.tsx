"use client";

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";

import { favicon } from "./leakGoogle";
import {
  BUILD_LINE, captionFont, foundWord, INTRO_TITLE, introCamera, OPEN_REPORT, REPORT_KICKER,
  type Box, type Camera, type CaptionView, type IntroGeo, type IntroView, type ScanReport,
} from "./videoStage";

const SANS = "var(--font-video-sans), Arial, system-ui, sans-serif";

const BG = "#15120f", SURFACE = "#1f1b17", SURFACE_2 = "#1a1713", INK = "#f3ece2", MUTED = "#bcb0a2", LINE = "#362f28";
const ACCENT = "#f0915f", ACCENT_SOFT = "#3a2519", BAD = "#ff8f80", BAD_SOFT = "#3d1c18";
const STROKE = "0 .07em 0 #000, .07em 0 0 #000, 0 -.07em 0 #000, -.07em 0 0 #000, .05em .05em 0 #000, -.05em .05em 0 #000, "
  + ".05em -.05em 0 #000, -.05em -.05em 0 #000, 0 .14em .25em rgb(0 0 0 / .55)";
const SERIF: CSSProperties = { fontFamily: "var(--font-video-serif), Georgia, serif" };
const f = (fontWeight: number, fontSize: string, lineHeight?: number): CSSProperties => ({ fontWeight, fontSize, lineHeight });
const BOX_W = 640, BOX_H = 720, PG_W = 390;

export function useStageWidth(ref: RefObject<HTMLElement | null>) {
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

export function Captions({ view, stageW }: { view: CaptionView; stageW: number }) {
  const hi = view.band === "hi";
  const px = view.plain ? Math.max(Math.min(13, stageW * 0.034), stageW * 0.026) : captionFont(stageW);
  return (
    <p data-captions data-band={view.band} data-plain={view.plain || undefined} aria-hidden="true"
      className="pointer-events-none absolute left-[2%] z-[3] m-0 w-[46%] text-center leading-[1.12] text-white"
      style={{
        fontFamily: SANS,
        [hi ? "top" : "bottom"]: hi ? "4%" : "16%",
        fontSize: px, fontWeight: view.plain ? 800 : 900, letterSpacing: ".01em", textShadow: STROKE,
        whiteSpace: view.plain ? "normal" : "nowrap", textTransform: view.plain ? "none" : "uppercase",
        transform: `scale(${view.scale.toFixed(3)})`, transformOrigin: hi ? "50% 0" : "50% 100%",
      }}>
      {view.words.map((w, i) => (
        <span key={i} data-on={i === view.on || undefined} className="inline-block"
          style={{ margin: "0 max(3px, .14em)", color: i === view.on ? "#ffd400" : undefined,
            transform: i === view.on ? `scale(${view.wordScale.toFixed(3)})` : undefined }}>
          {w}
        </span>
      ))}
    </p>
  );
}

function lay(el: HTMLElement, pg: HTMLElement): Box {
  let x = 0, y = 0;
  const w = el.offsetWidth, h = el.offsetHeight;
  for (let e: HTMLElement | null = el; e && e !== pg; e = e.offsetParent as HTMLElement | null) { x += e.offsetLeft; y += e.offsetTop; }
  return { x, y, w, h };
}

function Chip({ children, style }: { children: React.ReactNode; style?: CSSProperties }) {
  return (
    <span className="inline-flex items-center whitespace-nowrap" style={{
      padding: "4px 10px", borderRadius: 999, ...f(650, ".78rem", 1.3), background: BAD_SOFT, color: BAD, ...style,
    }}>{children}</span>
  );
}

const PILL_WORD: Record<string, string> = { live: "Live", cached: "Cached" };

function Report({ view, handle, report, cam, pgRef, cardRef, chipRef }: {
  view: IntroView; handle: string; report: ScanReport; cam: Camera | null;
  pgRef: RefObject<HTMLDivElement | null>; cardRef: RefObject<HTMLDivElement | null>; chipRef: RefObject<HTMLSpanElement | null>;
}) {
  const tabs: [string, number][] = [["Links", report.links], ["Images", report.images], ["Sites", report.sites]];
  return (
    <div ref={pgRef} data-page className="absolute left-0 top-0" style={{
      width: PG_W, minHeight: "100%", paddingTop: 40, background: BG, transformOrigin: "0 0",
      transform: cam ? `translate(${cam.x.toFixed(1)}px, ${cam.y.toFixed(1)}px) scale(${cam.z.toFixed(4)})` : "scale(.908)",
    }}>
      <div className="flex items-center" style={{ height: 64, padding: "0 18px", borderBottom: `1px solid ${LINE}` }}>
        <i className="ml-auto grid place-items-center" style={{ width: 44, height: 44, border: `1px solid ${LINE}`, borderRadius: 12, background: SURFACE_2 }}>
          <i className="block" style={{ width: 20, height: 2, borderRadius: 1, background: INK, boxShadow: `0 -7px 0 ${INK}, 0 7px 0 ${INK}` }} />
        </i>
      </div>
      <div ref={cardRef} style={{ minHeight: 760, margin: "16px 14px", padding: "26px 22px", border: `1px solid ${LINE}`, borderRadius: 28, background: SURFACE }}>
        <p className="m-0 uppercase" style={{ color: MUTED, ...f(600, ".8rem", 1.4), letterSpacing: ".08em" }}>{REPORT_KICKER}</p>
        <p data-handle className="m-0 truncate whitespace-nowrap" style={{ ...SERIF, marginTop: 6, fontSize: "1.6rem", fontWeight: 600, lineHeight: 1.2 }}>@{handle}</p>
        <div className="flex items-center" style={{ gap: 16, marginTop: 12 }}>
          <span ref={chipRef} data-found className="inline-flex whitespace-nowrap" style={{
            gap: ".25em", padding: "6px 14px", borderRadius: 999, ...f(650, ".95rem", 1.3), background: BAD_SOFT, color: BAD,
            transform: `scale(${view.chipPop.toFixed(3)})`, transformOrigin: "0 50%",
          }}><b>{view.found}</b>{foundWord(view.found)}</span>
          <span className="whitespace-nowrap underline" style={{ color: ACCENT, fontSize: ".92rem", fontWeight: 600, textUnderlineOffset: 3 }}>{OPEN_REPORT}</span>
        </div>
        <div className="flex" style={{ gap: 2, margin: "16px 0 2px", borderBottom: `1px solid ${LINE}` }}>
          {tabs.map(([label, n], i) => (
            <span key={label} data-tab={label} className="inline-flex items-center" style={{
              gap: 6, marginBottom: -1, padding: "10px 12px", borderBottom: `2px solid ${i ? "transparent" : ACCENT}`,
              color: i ? MUTED : ACCENT, ...f(600, ".95rem", 1),
            }}>
              {label} <b style={{ padding: "3px 8px", borderRadius: 999, background: i ? SURFACE_2 : ACCENT_SOFT, fontSize: ".8rem" }}>{n}</b>
            </span>
          ))}
        </div>
        {report.rows.slice(0, view.rows.length).map((row, i) => {
          const fav = favicon(row.site);
          return (
            <div key={i} data-row className="grid items-center" style={{
              gridTemplateColumns: "36px minmax(0, 1fr) auto 26px", gap: 10, minHeight: 52, padding: "6px 0",
              borderBottom: `1px dashed ${LINE}`, opacity: view.rows[i],
            }}>
              <i className="grid place-items-center font-bold not-italic text-white" style={{ width: 36, height: 36, borderRadius: 10, background: fav.color, fontSize: 15 }}>{fav.letter}</i>
              <span className="grid min-w-0">
                <b className="truncate" style={{ font: "600 .9rem/1.3 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" }}>{row.site}</b>
                <span className="truncate" style={{ color: MUTED, fontSize: ".84rem", lineHeight: 1.35 }}>{row.title}</span>
              </span>
              <Chip>{PILL_WORD[row.pill] ?? "Live"}</Chip>
              <i className="grid place-items-center not-italic" style={{ width: 26, height: 26, borderRadius: "50%", background: ACCENT_SOFT, color: ACCENT, ...f(700, ".8rem", 1) }}>↗</i>
            </div>
          );
        })}
        {view.more > 0 && <p data-more className="m-0" style={{ margin: "8px 0", color: MUTED, fontSize: ".88rem" }}>+ {view.more} more in the full report</p>}
      </div>
    </div>
  );
}

export function Intro({ view, handle, report, stageW, reduced }: {
  view: IntroView; handle: string; report: ScanReport; stageW: number; reduced: boolean;
}) {
  const scr = useRef<HTMLDivElement>(null), pg = useRef<HTMLDivElement>(null), card = useRef<HTMLDivElement>(null), chip = useRef<HTMLSpanElement>(null);
  const [geo, setGeo] = useState<IntroGeo | null>(null);
  useLayoutEffect(() => {
    const measure = () => {
      if (!scr.current || !pg.current || !card.current || !chip.current) return;
      setGeo({
        W: scr.current.clientWidth, H: scr.current.clientHeight, pgW: PG_W, pgH: pg.current.offsetHeight,
        card: lay(card.current, pg.current), chip: lay(chip.current, pg.current),
      });
    };
    measure();
    document.fonts?.ready.then(measure);
  }, [handle, report]);
  const cam = geo && introCamera(geo, view.u, reduced);
  const k = stageW / 2 / BOX_W;
  return (
    <div data-intro aria-hidden="true" className="pointer-events-none absolute left-1/2 top-0 z-[2]"
      style={{ width: BOX_W, height: BOX_H, transform: `scale(${k.toFixed(4)})`, transformOrigin: "0 0" }}>
      <div className="absolute grid justify-items-center" style={{
        fontFamily: SANS,
        left: "50%", top: "calc(50% + 20px)", width: 520, gap: 12, color: INK, opacity: view.opacity,
        transform: `translate(calc(-50% + ${view.x.toFixed(2)}px), calc(-50% + ${view.y.toFixed(2)}px)) scale(${view.scale.toFixed(4)})`,
      }}>
        <p className="m-0 text-center" style={{
          padding: "6px 22px 8px", borderRadius: 999, background: "rgb(21 18 15 / .92)", boxShadow: "0 10px 30px rgb(0 0 0 / .4)",
          ...f(700, "2.3rem", 1.15), letterSpacing: "-.01em",
        }}>
          {INTRO_TITLE[0]}<br />→ {INTRO_TITLE[1]} <em style={{ color: ACCENT }}>{INTRO_TITLE[2]}</em> {INTRO_TITLE[3]}
        </p>
        <div data-phone className="relative box-border" style={{
          width: 370, height: 470, padding: 8, borderRadius: 48, background: "#0b0a09", boxShadow: "0 0 0 2px #2a2520, 0 18px 50px rgb(0 0 0 / .55)",
        }}>
          <div ref={scr} className="relative h-full overflow-hidden" style={{ borderRadius: 40, background: BG }}>
            <Report view={view} handle={handle} report={report} cam={cam} pgRef={pg} cardRef={card} chipRef={chip} />
            <span className="absolute left-1/2 z-[3] block bg-black" style={{ top: 10, width: 96, height: 26, marginLeft: -48, borderRadius: 13 }} />
          </div>
        </div>
        <p data-build className="absolute m-0 box-border grid justify-items-center text-center" style={{
          left: "50%", bottom: 30, zIndex: 5, width: 480, marginLeft: -240, gap: 14, padding: "20px 22px 22px",
          border: `1.5px solid ${ACCENT}`, borderRadius: 24, background: "rgb(21 18 15 / .96)", boxShadow: "0 18px 50px rgb(0 0 0 / .6)",
          opacity: view.build.opacity, transform: `scale(${view.build.scale.toFixed(4)})`,
        }}>
          <span className="whitespace-nowrap" style={{ ...SERIF, fontSize: "2.45rem", fontWeight: 600, lineHeight: 1.1, letterSpacing: "-.01em" }}>
            {BUILD_LINE[0]} <em style={{ color: ACCENT }}>{BUILD_LINE[1]}</em> {BUILD_LINE[2]}
          </span>
          <span className="block w-full overflow-hidden" style={{ height: 10, borderRadius: 999, background: LINE }}>
            <i className="block h-full" style={{ width: `${(view.build.bar * 100).toFixed(1)}%`, borderRadius: 999, background: ACCENT }} />
          </span>
        </p>
      </div>
    </div>
  );
}
