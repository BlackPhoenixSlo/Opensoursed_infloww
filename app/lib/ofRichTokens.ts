export const COLORS = [
  { cls: "m-editor-fc__gray", css: "#8a96a3", label: "Grey" },
  { cls: "m-editor-fc__blue-1", css: "#00aff0", label: "Light blue" },
  { cls: "m-editor-fc__blue-2", css: "#1b98e0", label: "Medium blue" },
  { cls: "m-editor-fc__default", css: "", label: "Default" },
] as const;

export const SIZES = [
  { cls: "m-editor-fs__lg", font: "7", label: "Largest" },
  { cls: "m-editor-fs__l", font: "6", label: "Large" },
  { cls: "m-editor-fs__default", font: "3", label: "Default" },
  { cls: "m-editor-fs__s", font: "2", label: "Small" },
  { cls: "m-editor-fs__sm", font: "1", label: "Smallest" },
] as const;

export const COLOR_CLASSES: ReadonlySet<string> = new Set(COLORS.map((c) => c.cls));
export const SIZE_CLASSES: ReadonlySet<string> = new Set(SIZES.map((s) => s.cls));
export const DROP_CONTENT = /^(script|style|template|noscript|iframe|object|textarea|title|head)$/i;

export interface Run {
  text: string;
  bold: boolean;
  italic: boolean;
  classes: string;
  br?: boolean;
}

const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\u00a0/g, "&nbsp;");
const escapeAttr = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function runsHtml(runs: readonly Run[]): string {
  let out = "";
  const open: string[] = [];
  for (const r of runs) {
    // OF's measured wire nesting: span outermost, size class before colour, em inside strong.
    const want = r.br ? [] : [r.classes ? `span ${r.classes}` : "", r.bold ? "strong" : "", r.italic ? "em" : ""].filter(Boolean);
    let keep = 0;
    while (keep < open.length && keep < want.length && open[keep] === want[keep]) keep++;
    while (open.length > keep) out += `</${open.pop()!.split(" ")[0]}>`;
    for (const m of want.slice(keep)) {
      out += m.startsWith("span ") ? `<span class="${escapeAttr(m.slice(5))}">` : `<${m}>`;
      open.push(m);
    }
    out += r.br ? "<br>" : escape(r.text);
  }
  while (open.length) out += `</${open.pop()!.split(" ")[0]}>`;
  return out;
}
