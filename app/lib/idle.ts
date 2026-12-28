export const USER_INPUT_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart"] as const;
export const IDLE_INTERRUPTS = [...USER_INPUT_EVENTS.filter((e) => e !== "pointermove"), "scroll"];
export const PREFETCH_QUIET_MS = 2_500;
export const PREFETCH_IDLE_TIMEOUT_MS = 2_000;
const MOVE_THROTTLE_MS = 250;
const OPTS = { capture: true, passive: true } as const;

const byEvent = new Map<string, Set<() => void>>();
const handlers = new Map<string, EventListener>();
let lastMoveAt = -Infinity;

function fire(type: string) {
  if (type === "pointermove") {
    const now = Date.now();
    if (now >= lastMoveAt && now - lastMoveAt < MOVE_THROTTLE_MS) return;
    lastMoveAt = now;
  }
  const set = byEvent.get(type);
  if (set) for (const fn of [...set]) fn();
}

export function onUserInput(
  onInput: () => void,
  events: readonly string[] = USER_INPUT_EVENTS,
): () => void {
  for (const e of events) {
    let set = byEvent.get(e);
    if (!set) {
      byEvent.set(e, (set = new Set()));
      const h: EventListener = () => fire(e);
      handlers.set(e, h);
      window.addEventListener(e, h, OPTS);
    }
    set.add(onInput);
  }
  return () => {
    for (const e of events) {
      const set = byEvent.get(e);
      if (!set) continue;
      set.delete(onInput);
      if (set.size === 0) {
        byEvent.delete(e);
        const h = handlers.get(e);
        if (h) {
          handlers.delete(e);
          window.removeEventListener(e, h, OPTS);
        }
        if (e === "pointermove") lastMoveAt = -Infinity;
      }
    }
  };
}

export function onIdle(cb: () => void, timeout: number): () => void {
  if (typeof requestIdleCallback === "function") {
    const id = requestIdleCallback(() => cb(), { timeout });
    return () => cancelIdleCallback(id);
  }
  const t = setTimeout(cb, timeout);
  return () => clearTimeout(t);
}

export function afterDelayThenIdle(ms: number, run: () => void): () => void {
  let cancelIdle: (() => void) | null = null;
  const t = window.setTimeout(() => { cancelIdle = onIdle(run, PREFETCH_IDLE_TIMEOUT_MS); }, ms);
  return () => {
    window.clearTimeout(t);
    cancelIdle?.();
  };
}

export function whenVisible(fn: () => void): () => void {
  if (typeof document === "undefined" || !document.hidden) {
    fn();
    return () => {};
  }
  const onChange = () => {
    if (document.hidden) return;
    document.removeEventListener("visibilitychange", onChange);
    fn();
  };
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}
