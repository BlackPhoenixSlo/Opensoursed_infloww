import { PRIVACY_MIRROR_SECTIONS, type PrivacyMirrorSection } from "@/lib/privacy-mirror-pages";
import { findNavLink } from "@/lib/nav";

export type PrivacyRoute = { label: string; title: string; src: string } | null;

export const PRIVACY_MANAGER = "/privacy-manager";

export function privacyRouteOf(section: string, path: readonly string[], table: Record<string, PrivacyMirrorSection> = PRIVACY_MIRROR_SECTIONS): PrivacyRoute {
  const label = findNavLink(`${PRIVACY_MANAGER}/${section}`)?.label;
  const s = Object.hasOwn(table, section) ? table[section] : undefined;
  if (!label || !s) return null;
  const sub = path.join("/") || s.index;
  if (!Object.hasOwn(s.pages, sub)) return null;
  return { label, title: `${label}: ${s.pages[sub]}`, src: `/privacy-mirror/pages/${section}/${sub || "index"}.html` };
}
