import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, vi } from "vitest";

if (typeof HTMLElement !== "undefined") {
  afterEach(() => {
    cleanup();
  });
  afterAll(async () => {
    if (!vi.isFakeTimers()) await new Promise<void>((r) => setTimeout(r, 0));
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
    document.body.innerHTML = "";
    document.body.className = "";
    document.body.style.cssText = "";
    document.head.innerHTML = "";
    document.documentElement.className = "";
    document.documentElement.style.cssText = "";
  });
}
