import { ofPlainText } from "@/lib/ofRichText";
import type { PickedTemplate } from "./TemplatePicker";

const TOKEN = /\{name\}/gi;

const escapeHtml = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function fillNameText(text: string, name: string | null | undefined, html = false): string {
  const n = (name ?? "").trim();
  if (!n) return text;
  const v = html ? escapeHtml(n) : n;
  return text.replace(TOKEN, () => v);
}

export function fillName(t: PickedTemplate, name: string | null | undefined): PickedTemplate {
  const text = fillNameText(t.text, name);
  const displayText = fillNameText(t.displayText, name, true);
  return text === t.text && displayText === t.displayText ? t : { ...t, text, displayText };
}

const PLACEHOLDER = /\{(?:name|city|age|job|hobby|pet)\}/i;

export function hasScriptPlaceholder(text: string): boolean {
  return PLACEHOLDER.test(text) || PLACEHOLDER.test(ofPlainText(text));
}
