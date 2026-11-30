import type { CSSProperties, ReactNode, Ref } from "react";

import { favicon } from "./leakGoogle";
import { foundWord, OPEN_REPORT, REPORT_KICKER, type ReportCounts, type ScanRow } from "./videoStage";

export const SURFACE_2 = "#1a1713", LINE = "#362f28", ACCENT = "#f0915f";
export const SERIF: CSSProperties = { fontFamily: "var(--font-video-serif), Georgia, serif" };
export const f = (fontWeight: number, fontSize: string, lineHeight?: number): CSSProperties => ({ fontWeight, fontSize, lineHeight });

const palette = {
  surface: "var(--surface, #1f1b17)",
  surface2: `var(--surface-2, ${SURFACE_2})`,
  ink: "var(--ink, #f3ece2)",
  muted: "var(--muted, #bcb0a2)",
  line: `var(--line, ${LINE})`,
  accent: `var(--accent, ${ACCENT})`,
  accentSoft: "var(--accent-soft, #3a2519)",
  bad: "var(--bad, #ff8f80)",
  badSoft: "var(--bad-soft, #3d1c18)",
};

function Chip({ children, style }: { children: React.ReactNode; style?: CSSProperties }) {
  return (
    <span className="inline-flex items-center whitespace-nowrap" style={{
      display: "inline-flex", padding: "4px 10px", borderRadius: 999, ...f(650, ".78rem", 1.3), background: palette.badSoft, color: palette.bad, ...style,
    }}>{children}</span>
  );
}

const PILL_WORD: Record<ScanRow["pill"], string> = { live: "Live", cached: "Cached" };

export function ScanReportCard({ handle, found, chipPop, tabs, partial, rows, more, cardRef, chipRef, children }: ReportCounts & {
  handle: string; chipPop: number;
  rows: (ScanRow & { opacity: number })[];
  cardRef?: Ref<HTMLDivElement>; chipRef: Ref<HTMLSpanElement>; children?: ReactNode;
}) {
  return (
    <div ref={cardRef} style={{ minHeight: 760, margin: "16px 14px", padding: "26px 22px", border: `1px solid ${palette.line}`, borderRadius: 28, background: palette.surface, color: palette.ink }}>
      <p className="m-0 uppercase" style={{ color: palette.muted, ...f(600, ".8rem", 1.4), letterSpacing: ".08em" }}>{REPORT_KICKER}</p>
      <p data-handle className="m-0 truncate whitespace-nowrap" style={{ ...SERIF, marginTop: 6, fontSize: "1.6rem", fontWeight: 600, lineHeight: 1.2 }}>@{handle}</p>
      <div className="flex items-center" style={{ gap: 16, marginTop: 12 }}>
        <span ref={chipRef} data-found className="inline-flex whitespace-nowrap" style={{
          display: "inline-flex", gap: ".25em", padding: "6px 14px", borderRadius: 999, ...f(650, ".95rem", 1.3), background: palette.badSoft, color: palette.bad,
          transform: `scale(${chipPop.toFixed(3)})`, transformOrigin: "0 50%",
        }}>{found === null ? "Link total unavailable" : <><b>{found}</b>{foundWord(found)}</>}</span>
        <span className="whitespace-nowrap underline" style={{ color: palette.accent, fontSize: ".92rem", fontWeight: 600, textUnderlineOffset: 3 }}>{OPEN_REPORT}</span>
      </div>
      <div className="flex" style={{ gap: 2, margin: "16px 0 2px", borderBottom: `1px solid ${palette.line}` }}>
        {(["Links", "Images", "Sites"] as const).map((label, i) => (
          <span key={label} data-tab={label} className="inline-flex items-center" style={{
            display: "inline-flex", gap: 6, marginBottom: -1, padding: "10px 12px", borderBottom: `2px solid ${i ? "transparent" : palette.accent}`,
            color: i ? palette.muted : palette.accent, ...f(600, ".95rem", 1),
          }}>
            {label}{tabs[i] !== null && <> <b style={{ padding: "3px 8px", borderRadius: 999, background: i ? palette.surface2 : palette.accentSoft, fontSize: ".8rem" }}>{partial && i > 0 ? `≥${tabs[i]}` : tabs[i]}</b></>}
          </span>
        ))}
      </div>
      {rows.map((row, i) => {
        const fav = favicon(row.site);
        return (
          <div key={i} data-row className="grid items-center" style={{
            gridTemplateColumns: "36px minmax(0, 1fr) auto 26px", gap: 10, minHeight: 52, padding: "6px 0",
            borderBottom: `1px dashed ${palette.line}`, opacity: row.opacity,
          }}>
            <i className="grid place-items-center font-bold not-italic text-white" style={{ width: 36, height: 36, borderRadius: 10, background: fav.color, fontSize: 15 }}>{fav.letter}</i>
            <span className="grid min-w-0" style={{ display: "grid" }}>
              <b className="truncate" style={{ font: "600 .9rem/1.3 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" }}>{row.site}</b>
              <span className="truncate" style={{ color: palette.muted, fontSize: ".84rem", lineHeight: 1.35 }}>{row.title}</span>
            </span>
            <Chip>{PILL_WORD[row.pill]}</Chip>
            <i className="grid place-items-center not-italic" style={{ width: 26, height: 26, borderRadius: "50%", background: palette.accentSoft, color: palette.accent, ...f(700, ".8rem", 1) }}>↗</i>
          </div>
        );
      })}
      {more > 0 && <p data-more className="m-0" style={{ margin: "8px 0", color: palette.muted, fontSize: ".88rem" }}>+ {more} more in the full report</p>}
      {children}
    </div>
  );
}
