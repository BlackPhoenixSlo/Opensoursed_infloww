"use client";

import { type RefObject } from "react";

import { usePopupDismiss, type PopupDismissOptions } from "@/hooks/usePopupDismiss";

export function useMenuDismiss(
  ref: RefObject<HTMLElement | null>,
  open: boolean,
  close: () => void,
  escape: () => void = close,
  opts?: Omit<PopupDismissOptions, "onEscape">,
) {
  usePopupDismiss(ref, open, close, { ...opts, onEscape: escape });
}
