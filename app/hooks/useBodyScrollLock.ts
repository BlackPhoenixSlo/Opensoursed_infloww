"use client";

import { useEffect } from "react";

let lockCount = 0;
let prevOverflowY = "";
let prevPaddingRight = "";

export function useBodyScrollLock() {
  useEffect(() => {
    const { body, documentElement } = document;
    if (lockCount === 0) {
      prevOverflowY = body.style.overflowY;
      prevPaddingRight = body.style.paddingRight;
      const scrollbar = documentElement.clientWidth > 0
        ? Math.max(0, window.innerWidth - documentElement.clientWidth)
        : 0;
      body.style.overflowY = "hidden";
      if (scrollbar > 0) {
        const current = parseFloat(getComputedStyle(body).paddingRight) || 0;
        body.style.paddingRight = `${current + scrollbar}px`;
      }
    }
    lockCount += 1;
    return () => {
      lockCount = Math.max(0, lockCount - 1);
      if (lockCount === 0) {
        body.style.overflowY = prevOverflowY;
        body.style.paddingRight = prevPaddingRight;
      }
    };
  }, []);
}
