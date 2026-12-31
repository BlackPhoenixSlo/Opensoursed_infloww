import { useCallback, useLayoutEffect, useMemo, useReducer, useRef, type PointerEvent as ReactPointerEvent } from "react";

import {
  applyHeldOrder, initialOrderHold, ORDER_HOLD_IDLE_MS, orderHoldReducer,
} from "./fanListOrderHold";

export function useFanListOrderHold<T>(rows: readonly T[], view: string, keyOf: (row: T) => string) {
  const [orderHold, dispatchOrderHold] = useReducer(orderHoldReducer<T>, view, initialOrderHold<T>);
  if (orderHold.view !== view) dispatchOrderHold({ type: "resetFor", view });
  const activeHeld = orderHold.view === view ? orderHold.held : null;
  const { rows: shownRows, tail: heldTail } = useMemo(
    () => applyHeldOrder(rows, activeHeld, keyOf),
    [rows, activeHeld, keyOf],
  );
  if (heldTail.length > 0) dispatchOrderHold({ type: "adoptTail", tail: heldTail });
  const shownRowsRef = useRef<readonly T[]>(shownRows);
  shownRowsRef.current = shownRows;
  const movingRef = useRef(false);
  movingRef.current = orderHold.view === view && orderHold.moving;
  const holdIdleTimerRef = useRef<number | null>(null);
  const releaseTimerRef = useRef<number | null>(null);
  const pressCleanupRef = useRef<(() => void) | null>(null);
  const clearHoldIdleTimer = useCallback(() => {
    if (holdIdleTimerRef.current != null) {
      window.clearTimeout(holdIdleTimerRef.current);
      holdIdleTimerRef.current = null;
    }
  }, []);
  const clearPress = useCallback(() => {
    pressCleanupRef.current?.();
    pressCleanupRef.current = null;
    if (releaseTimerRef.current != null) {
      window.clearTimeout(releaseTimerRef.current);
      releaseTimerRef.current = null;
    }
  }, []);
  useLayoutEffect(() => () => {
    clearHoldIdleTimer();
    clearPress();
  }, [view, clearHoldIdleTimer, clearPress]);
  const endPress = useCallback(() => {
    clearPress();
    dispatchOrderHold({ type: "pressEnd" });
  }, [clearPress]);
  const onPointerMove = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse") return;
    const pointerUpLost = e.buttons === 0 && pressCleanupRef.current != null;
    if (pointerUpLost) endPress();
    if (!movingRef.current && shownRowsRef.current.length === 0) return;
    clearHoldIdleTimer();
    holdIdleTimerRef.current = window.setTimeout(() => {
      holdIdleTimerRef.current = null;
      movingRef.current = false;
      dispatchOrderHold({ type: "idle" });
    }, ORDER_HOLD_IDLE_MS);
    if (!movingRef.current) {
      movingRef.current = true;
      dispatchOrderHold({ type: "move", rows: shownRowsRef.current });
    }
  }, [clearHoldIdleTimer, endPress]);
  const onPointerLeave = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse") return;
    clearHoldIdleTimer();
    if (!movingRef.current) return;
    movingRef.current = false;
    dispatchOrderHold({ type: "leave" });
  }, [clearHoldIdleTimer]);
  const onPointerDown = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || e.ctrlKey) return;
    if (!(e.target instanceof Element) || !e.target.closest("[data-chat-row]")) return;
    clearPress();
    const releaseAfterClick = () => {
      clearPress();
      releaseTimerRef.current = window.setTimeout(endPress, 0);
    };
    window.addEventListener("pointerup", releaseAfterClick);
    window.addEventListener("pointercancel", endPress);
    window.addEventListener("blur", endPress);
    pressCleanupRef.current = () => {
      window.removeEventListener("pointerup", releaseAfterClick);
      window.removeEventListener("pointercancel", endPress);
      window.removeEventListener("blur", endPress);
    };
    dispatchOrderHold({ type: "pressStart", rows: shownRowsRef.current });
  }, [clearPress, endPress]);
  return { shownRows, onPointerMove, onPointerLeave, onPointerDown };
}
