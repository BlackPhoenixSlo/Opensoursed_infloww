"use client";

import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type RefObject } from "react";

import { EXIT_GHOST } from "@/hooks/layerMarks";

export const POPUP_Z = "z-[70]";
const noSubscribe = () => () => {};

export function useHydrated(): boolean {
  return useSyncExternalStore(noSubscribe, () => true, () => false);
}

export interface PopupDismissOptions {
  extraRefs?: readonly (RefObject<HTMLElement | null> | undefined)[];
  isInside?: (target: Node) => boolean;
  onEscape?: () => void;
  escape?: boolean;
  exclusive?: boolean;
}

interface PopupEntry {
  getRoots: () => (HTMLElement | null | undefined)[];
  isInside?: (target: Node) => boolean;
  onClose: () => void;
  onEscape: () => void;
  escape: boolean;
  exclusive: boolean;
  openers: HTMLElement[];
}

const FOCUSABLE = "button, a[href], input, select, textarea, summary, [tabindex]";
const portalOwners = new WeakMap<Node, HTMLElement>();
const popupStack: PopupEntry[] = [];
let topModalGetter: (() => HTMLElement | null) | null = null;
let listening = false;
let pressed: HTMLElement | null = null;

if (typeof document !== "undefined") {
  const press = (e: Event) => {
    const el = e.target instanceof Element ? e.target.closest<HTMLElement>(FOCUSABLE) : null;
    if (!el) return;
    pressed = el;
    setTimeout(() => {
      if (pressed === el) pressed = null;
    }, 0);
  };
  document.addEventListener("pointerdown", press, true);
  document.addEventListener("click", press, true);
}

// Safari never focuses a clicked button, and a panel's autoFocus runs before the push effect: the pressed control is the opener, focus only its fallback.
function openersNow(): HTMLElement[] {
  const at = document.activeElement;
  const focused = at instanceof HTMLElement && at !== document.body ? at : null;
  return [pressed, focused].filter((el, i, all): el is HTMLElement => !!el && all.indexOf(el) === i);
}

export function registerTopModalGetter(fn: () => HTMLElement | null) {
  topModalGetter = fn;
}

export function usePortalOwner(
  panelRef: RefObject<HTMLElement | null>,
  ownerRef: RefObject<HTMLElement | null>,
  active: boolean,
) {
  useLayoutEffect(() => {
    if (!active) return;
    const panel = panelRef.current;
    const owner = ownerRef.current;
    if (!panel || !owner) return;
    portalOwners.set(panel, owner);
    return () => {
      if (portalOwners.get(panel) === owner) portalOwners.delete(panel);
    };
  }, [panelRef, ownerRef, active]);
}

export function directPortalOwner(node: Node): HTMLElement | null {
  return portalOwners.get(node) ?? null;
}

function ownerOfPortal(node: Node): HTMLElement | null {
  let cur: Node | null = node;
  while (cur) {
    const owner = portalOwners.get(cur);
    if (owner) return owner;
    cur = cur.parentNode;
  }
  return null;
}

export function isInsidePopup(roots: readonly (HTMLElement | null | undefined)[], target: Node | null): boolean {
  let cur: Node | null = target;
  const seen = new Set<Node>();
  while (cur && !seen.has(cur)) {
    for (let i = 0; i < roots.length; i++) {
      const r = roots[i];
      if (r && r.contains(cur)) return true;
    }
    seen.add(cur);
    cur = ownerOfPortal(cur);
  }
  return false;
}

function isInsideEntry(entry: PopupEntry, target: Node | null): boolean {
  if (!target) return false;
  if (isInsidePopup(entry.getRoots(), target)) return true;
  return entry.isInside?.(target) ?? false;
}

function bodyChildOf(el: Element): Element | null {
  let n: Element | null = el;
  while (n && n.parentElement !== document.body) n = n.parentElement;
  return n;
}

function isBlockedByModal(roots: HTMLElement[]): boolean {
  const topModal = topModalGetter?.() ?? null;
  if (topModal && !roots.some((r) => isInsidePopup([topModal], r))) return true;
  const at = document.activeElement;
  const activeModal = at instanceof Element ? (at.closest('[aria-modal="true"]') as HTMLElement | null) : null;
  if (activeModal && activeModal !== topModal && !roots.some((r) => isInsidePopup([activeModal], r))) return true;
  const primary = roots[0];
  if (primary) {
    const primaryBody = bodyChildOf(primary);
    const modals = document.querySelectorAll<HTMLElement>('[aria-modal="true"]');
    for (let i = 0; i < modals.length; i++) {
      const m = modals[i];
      if (m === topModal || m === activeModal) continue;
      if (m.hidden || m.getAttribute("data-state") === "closed" || m.closest(`[hidden], .${EXIT_GHOST}`)) continue;
      if (roots.some((r) => isInsidePopup([m], r))) continue;
      const mBody = bodyChildOf(m);
      if (primaryBody && mBody && mBody !== primaryBody && (primaryBody.compareDocumentPosition(mBody) & Node.DOCUMENT_POSITION_FOLLOWING)) {
        return true;
      }
    }
  }
  return false;
}

function onDocPointerDown(e: Event) {
  const target = e.target as Node | null;
  const el = target instanceof Element ? target : target?.parentElement;
  const modal = el?.closest<HTMLElement>("[data-oi-modal-root] > *") ?? null;
  for (const entry of [...popupStack]) {
    if (isInsideEntry(entry, target)) continue;
    if (modal && !entry.getRoots().some((r) => r && isInsidePopup([modal], r))) continue;
    entry.onClose();
  }
}

const TRIGGER = "[aria-expanded],[aria-haspopup]";

function guessTrigger(primary: HTMLElement | undefined): HTMLElement | null {
  if (!primary) return null;
  return primary.matches(TRIGGER) ? primary
    : primary.querySelector<HTMLElement>(TRIGGER) ?? primary.querySelector<HTMLElement>("button");
}

function refocusOpener(openers: HTMLElement[]) {
  if (openers.length === 0) return;
  setTimeout(() => {
    const at = document.activeElement;
    if (at && at !== document.body && at.isConnected) return;
    openers.find((el) => el.isConnected)?.focus({ preventScroll: true });
  }, 0);
}

function onDocKeyDown(e: KeyboardEvent) {
  if (e.key !== "Escape" || e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
  for (let i = popupStack.length - 1; i >= 0; i--) {
    const entry = popupStack[i];
    if (!entry.escape) continue;
    const roots = entry.getRoots().filter((r): r is HTMLElement => !!r);
    if (isBlockedByModal(roots)) continue;
    e.preventDefault();
    e.stopImmediatePropagation();
    const active = document.activeElement;
    const hadFocus = !!active && active !== document.body && isInsidePopup(roots, active);
    entry.onEscape();
    if (hadFocus) refocusOpener([...entry.openers, guessTrigger(roots[0])].filter((el): el is HTMLElement => !!el));
    return;
  }
}

function onWinBlur() {
  const active = document.activeElement;
  if (!active || active.tagName !== "IFRAME") return;
  for (const entry of [...popupStack]) {
    if (!isInsideEntry(entry, active)) entry.onClose();
  }
}

function syncListeners() {
  if (typeof document === "undefined") return;
  if (popupStack.length > 0 && !listening) {
    document.addEventListener("pointerdown", onDocPointerDown, true);
    document.addEventListener("mousedown", onDocPointerDown, true);
    document.addEventListener("keydown", onDocKeyDown, true);
    window.addEventListener("blur", onWinBlur);
    listening = true;
  } else if (popupStack.length === 0 && listening) {
    document.removeEventListener("pointerdown", onDocPointerDown, true);
    document.removeEventListener("mousedown", onDocPointerDown, true);
    document.removeEventListener("keydown", onDocKeyDown, true);
    window.removeEventListener("blur", onWinBlur);
    listening = false;
  }
}

function areNested(aRoots: HTMLElement[], bRoots: HTMLElement[]): boolean {
  return aRoots.some((r) => isInsidePopup(bRoots, r)) || bRoots.some((r) => isInsidePopup(aRoots, r));
}

export function usePopupDismiss(
  ref: RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
  opts?: PopupDismissOptions,
) {
  const stateRef = useRef({ ref, onClose, opts });
  useLayoutEffect(() => {
    stateRef.current = { ref, onClose, opts };
  });
  const exclusive = opts?.exclusive ?? true;

  useEffect(() => {
    if (!open) return;
    const getRoots = () => {
      const { ref: r, opts: o } = stateRef.current;
      const out: (HTMLElement | null | undefined)[] = [r.current];
      if (o?.extraRefs) {
        for (let i = 0; i < o.extraRefs.length; i++) out.push(o.extraRefs[i]?.current);
      }
      return out;
    };
    const entry: PopupEntry = {
      getRoots,
      isInside: (t) => stateRef.current.opts?.isInside?.(t) ?? false,
      onClose: () => stateRef.current.onClose(),
      onEscape: () => (stateRef.current.opts?.onEscape ?? stateRef.current.onClose)(),
      get escape() {
        return stateRef.current.opts?.escape ?? true;
      },
      exclusive,
      openers: openersNow(),
    };

    const myRoots = getRoots().filter((r): r is HTMLElement => !!r);
    let insertAt = popupStack.length;
    if (myRoots.length > 0) {
      const toClose: PopupEntry[] = [];
      for (let i = 0; i < popupStack.length; i++) {
        const other = popupStack[i];
        const otherRoots = other.getRoots().filter((r): r is HTMLElement => !!r);
        if (otherRoots.some((r) => isInsidePopup(myRoots, r))) {
          if (i < insertAt) insertAt = i;
          continue;
        }
        if (exclusive && other.exclusive && otherRoots.length > 0 && !areNested(myRoots, otherRoots)) {
          toClose.push(other);
        }
      }
      for (const other of toClose) other.onClose();
    }

    popupStack.splice(Math.min(insertAt, popupStack.length), 0, entry);
    syncListeners();
    return () => {
      const idx = popupStack.indexOf(entry);
      if (idx >= 0) popupStack.splice(idx, 1);
      syncListeners();
    };
  }, [open, exclusive]);
}

export function useFixedAnchor(
  anchorRef: RefObject<HTMLElement | null>,
  open: boolean,
  fullWidthBelowSm = false,
): { top: number; right: number; left?: number } | null {
  const [pos, setPos] = useState<{ top: number; right: number; left?: number } | null>(null);
  useLayoutEffect(() => {
    if (!open) return;
    const update = () => {
      const r = anchorRef.current?.getBoundingClientRect();
      if (!r) return;
      const top = r.bottom + 4;
      if (fullWidthBelowSm && window.innerWidth < 640) {
        setPos({ top, left: 8, right: 8 });
      } else {
        setPos({ top, right: Math.max(8, window.innerWidth - r.right) });
      }
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [anchorRef, open, fullWidthBelowSm]);
  return open ? pos : null;
}
