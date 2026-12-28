import { LOYALFANS_MANAGER, LOYALFANS_REDIRECTS, type MirrorTable } from "@/lib/loyalfans-mirror-nav";
import { LOYALFANS_MIRROR_PAGES } from "@/lib/loyalfans-mirror-pages";
import { NOT_CAPTURED } from "@/lib/loyalfans-mirror-not-captured";
import { withCreator } from "@/lib/mirrorFrame";

export type LoyalfansRoute =
  | { kind: "redirect"; to: string }
  | { kind: "mirror"; key: string; label: string; title: string; src: string }
  | { kind: "notYet"; label: string; title: string }
  | null;

const labelOf = (id: string) => {
  const words = id.slice(id.lastIndexOf("/") + 1).replace(/^state-/, "").replaceAll("-", " ");
  return words[0].toUpperCase() + words.slice(1);
};

export function loyalfansRouteOf(path: readonly string[], creator: string | null, table: MirrorTable = LOYALFANS_MIRROR_PAGES): LoyalfansRoute {
  const key = path.join("/");
  if (Object.hasOwn(LOYALFANS_REDIRECTS, key)) return { kind: "redirect", to: withCreator(`${LOYALFANS_MANAGER}/${LOYALFANS_REDIRECTS[key]}`, creator) };
  const mirrored = Object.hasOwn(table, key);
  if (!mirrored && !NOT_CAPTURED.has(key)) return null;
  const own = mirrored ? table[key] : labelOf(key);
  const parent = key.replace(/\/state-[^/]+$/, "");
  const label = Object.hasOwn(table, parent) ? table[parent] : own;
  const title = label === own ? label : `${label}: ${own}`;
  if (!mirrored) return { kind: "notYet", label, title };
  return { kind: "mirror", key, label, title, src: `/loyalfans-mirror/pages/${key}.html` };
}
