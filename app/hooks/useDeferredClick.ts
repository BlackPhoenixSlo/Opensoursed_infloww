import { useCallback, useLayoutEffect, useRef } from "react";

const DOUBLE_CLICK_MS = 250;

export function useDeferredClick() {
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const cancel = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
  }, []);
  const defer = useCallback((onClick: () => void) => {
    cancel();
    timer.current = setTimeout(() => {
      timer.current = undefined;
      onClick();
    }, DOUBLE_CLICK_MS);
  }, [cancel]);
  useLayoutEffect(() => cancel, [cancel]);
  return { defer, cancel };
}
