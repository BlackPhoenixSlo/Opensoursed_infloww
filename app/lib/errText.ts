import { codeText } from "@/lib/refusalDetail";

export const errText = (e: unknown, fallback = "failed"): string => {
  const text = (e instanceof Error ? e.message : String(e ?? "")) || fallback;
  return codeText(text) ?? text;
};
