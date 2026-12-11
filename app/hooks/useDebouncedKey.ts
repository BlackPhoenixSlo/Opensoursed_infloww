"use client";

import { useEffect, useState } from "react";

export function useDebouncedKey<T>(key: T, ms: number): T {
  const [state, setState] = useState({ key, shown: key, at: 0 });
  let current = state;
  if (state.key !== key) {
    // Adjusting state during render (not an effect) is what makes the non-rapid case synchronous.
    const at = Date.now();
    current = { key, shown: at - state.at < ms ? state.shown : key, at };
    setState(current);
  }
  const pending = current.shown !== current.key;
  useEffect(() => {
    if (!pending) return;
    const t = window.setTimeout(() => setState((s) => ({ ...s, shown: s.key })), ms);
    return () => window.clearTimeout(t);
  }, [pending, current.key, ms]);
  return current.shown;
}
