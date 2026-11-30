"use client";

import { useCallback, useLayoutEffect, useRef, useState, type RefObject } from "react";

import { ACCENT, LINE, SERIF, SURFACE_2, ScanReportCard, f } from "./ScanReportCard";
import { BOX_H, BOX_W, PG_W, lay } from "./videoStageGeometry";
import {
  BUILD_LINE, captionFont, INTRO_TITLE, introCamera,
  type Camera, type CaptionView, type IntroGeo, type IntroView, type OfferReport,
} from "./videoStage";

const SANS = "var(--font-video-sans), Arial, system-ui, sans-serif";

const BG = "#15120f", INK = "#f3ece2";
const STROKE = "0 .07em 0 #000, .07em 0 0 #000, 0 -.07em 0 #000, -.07em 0 0 #000, .05em .05em 0 #000, -.05em .05em 0 #000, "
  + ".05em -.05em 0 #000, -.05em -.05em 0 #000, 0 .14em .25em rgb(0 0 0 / .55)";

export function useStageWidth() {
  const [width, setWidth] = useState(0);
  const stageRef = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [stageRef, width] as const;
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

function Report({ view, handle, report, cam, pgRef, cardRef, chipRef }: {
  view: IntroView; handle: string; report: OfferReport; cam: Camera | null;
  pgRef: RefObject<HTMLDivElement | null>; cardRef: RefObject<HTMLDivElement | null>; chipRef: RefObject<HTMLSpanElement | null>;
}) {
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
      <ScanReportCard {...view} handle={handle}
        rows={report.rows.slice(0, view.rows.length).map((row, i) => ({ ...row, opacity: view.rows[i] }))}
        cardRef={cardRef} chipRef={chipRef} />
    </div>
  );
}

export function Intro({ view, handle, report, stageW, reduced }: {
  view: IntroView; handle: string; report: OfferReport; stageW: number; reduced: boolean;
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
