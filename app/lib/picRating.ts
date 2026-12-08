export interface PicFields {
  length_band?: string;
  girth?: string;
  circumcised?: string;
  state?: string;
  balls?: string;
  pubes?: string;
  stands_out?: string[];
  photo_quality?: string;
}
export interface PicRatingView {
  bucket: string | null;
  desc: string | null;
  score?: number | null;
  fields?: PicFields | null;
}

const GRID: [keyof PicFields, string][] = [
  ["length_band", "Est. length"], ["girth", "Girth"], ["circumcised", "Cut / uncut"], ["state", "Hard / soft"],
  ["balls", "Balls"], ["pubes", "Pubes"], ["stands_out", "Stands out"], ["photo_quality", "Photo"],
];

const LENGTH: Record<string, string> = {
  "<5in": "under 5 in", "5-6in": "5-6 in", "6-7in": "6-7 in", "7-8in": "7-8 in", "8in+": "8+ in",
};

function fieldText(key: keyof PicFields, v: string | string[] | undefined): string {
  const raw = Array.isArray(v) ? v.join(", ") : (v ?? "");
  if (!raw) return "unclear";
  if (key === "length_band") return LENGTH[raw] ? `${LENGTH[raw]} (est.)` : raw;
  return raw.replaceAll("_", " ");
}

export function picRatingRows(r: PicRatingView | null | undefined): [string, string][] {
  if (!r || !r.bucket) return [];
  const rows: [string, string][] = [["Score", r.score != null ? `${r.score}/10 · ${r.bucket}` : r.bucket]];
  if (r.fields) for (const [k, label] of GRID) rows.push([label, fieldText(k, r.fields[k])]);
  if (r.desc) rows.push(["Description", r.desc]);
  return rows;
}

export function probsLine(probs: Record<string, number> | null | undefined, top = 3): string | null {
  const xs = Object.entries(probs ?? {}).filter(([, p]) => Number.isFinite(p)).sort((a, b) => b[1] - a[1]).slice(0, top);
  return xs.length ? xs.map(([k, p]) => `${k} ${p.toFixed(2)}`).join(", ") : null;
}
