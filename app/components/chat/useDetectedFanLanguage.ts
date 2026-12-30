import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { DEFAULT_TRANSLATE_TARGET, useEffectiveTranslateMode, useTranslateTarget } from "@/hooks/useTranslateMode";
import { useTranslations, type BubbleTranslation } from "@/hooks/useTranslations";
import { useTranslateOnSend } from "@/lib/appliedSettings";
import type { FanId } from "@/lib/fanId";
import { DETECT_LAST, detectionFailed, stickyFanLanguage, useFanLanguage, useRememberedFanLanguage, useSendTranslated } from "@/lib/fanLanguage";
import { ofPlainText } from "@/lib/ofRichText";
import type { OFMessage } from "@/lib/relay";

import { translationHintForSide } from "./bubbleTranslationView";
import { resolveSide } from "./messageListParts";
import { SEND_TRANSLATE_TIMEOUT_MS } from "./outboundSend";

export type ThreadTranslations = Record<"left" | "right", Map<string, BubbleTranslation | null>>;

function entriesUnchanged(
  list: string[],
  map: Map<string, BubbleTranslation | null>,
  snap: Map<string, BubbleTranslation | null | undefined>,
): boolean {
  for (const t of list) {
    if (!snap.has(t) || snap.get(t) !== map.get(t)) return false;
  }
  return true;
}

function snapshotEntries(
  list: string[],
  map: Map<string, BubbleTranslation | null>,
): Map<string, BubbleTranslation | null | undefined> {
  const snap = new Map<string, BubbleTranslation | null | undefined>();
  for (const t of list) snap.set(t, map.get(t));
  return snap;
}

export function useThreadTranslations(
  messages: OFMessage[], ownerUserId: number | string | null, enabled: boolean,
  accountId: string | null, fanId: FanId | null, hint: string | null, target: string,
): ThreadTranslations {
  const texts = useMemo(() => {
    const bySide: Record<"left" | "right", string[]> = { left: [], right: [] };
    if (enabled) {
      for (const message of messages) {
        if (message.text) bySide[hint ? resolveSide(message, ownerUserId) : "left"].push(ofPlainText(message.text));
      }
    }
    return bySide;
  }, [enabled, hint, messages, ownerUserId]);
  const left = useTranslations(texts.left, enabled, accountId, translationHintForSide("left", hint), fanId, target);
  const right = useTranslations(texts.right, enabled && !!hint, accountId, translationHintForSide("right", hint), fanId, target);
  const committedRef = useRef<{
    enabled: boolean;
    left: Map<string, BubbleTranslation | null>;
    right: Map<string, BubbleTranslation | null>;
    hint: string | null;
    leftSnap: Map<string, BubbleTranslation | null | undefined>;
    rightSnap: Map<string, BubbleTranslation | null | undefined>;
    value: ThreadTranslations;
  } | null>(null);
  const prev = committedRef.current;
  const unchanged = prev !== null
    && prev.enabled === enabled
    && prev.left === left
    && prev.right === right
    && prev.hint === hint
    && entriesUnchanged(texts.left, left, prev.leftSnap)
    && (!hint || entriesUnchanged(texts.right, right, prev.rightSnap));
  const nextEntry = unchanged
    ? null
    : {
        enabled,
        left,
        right,
        hint,
        leftSnap: snapshotEntries(texts.left, left),
        rightSnap: hint ? snapshotEntries(texts.right, right) : new Map<string, BubbleTranslation | null | undefined>(),
        value: { left, right: hint ? right : left },
      };
  useLayoutEffect(() => {
    if (nextEntry) committedRef.current = nextEntry;
  });
  return nextEntry ? nextEntry.value : prev!.value;
}

const EMPTY_STRINGS: string[] = [];

export function useDetectedFanLanguage(
  messages: OFMessage[], ownerUserId: number | string | null, accountId: string, fanId: FanId,
) {
  const { on: reading } = useEffectiveTranslateMode(accountId);
  const [sendTranslated] = useSendTranslated(accountId);
  const sendAllowed = useTranslateOnSend(accountId);
  const [hint] = useFanLanguage(accountId, fanId);
  const [target] = useTranslateTarget();
  const detect = !hint && (reading || (sendAllowed && sendTranslated));
  const inbound = useMemo(() => {
    if (!detect) return EMPTY_STRINGS;
    const out: string[] = [];
    for (let i = messages.length - 1; i >= 0 && out.length < DETECT_LAST; i--) {
      const m = messages[i];
      if (m.text && resolveSide(m, ownerUserId) === "left") out.push(ofPlainText(m.text));
    }
    return out.reverse();
  }, [detect, messages, ownerUserId]);
  const translations = useThreadTranslations(messages, ownerUserId, reading, accountId, fanId, hint, target);
  const detection = useTranslations(inbound, detect, accountId, null, fanId, DEFAULT_TRANSLATE_TARGET);
  const asked = detect ? inbound.filter((text) => text.trim()) : EMPTY_STRINGS;
  const pending = detect && asked.some((text) => !detection.has(text));
  const scope = JSON.stringify([accountId, String(fanId)]);
  const [timedOutScope, setTimedOutScope] = useState<string | null>(null);
  useEffect(() => {
    if (!pending) return;
    const timer = setTimeout(() => setTimedOutScope(scope), SEND_TRANSLATE_TIMEOUT_MS);
    return () => {
      clearTimeout(timer);
      setTimedOutScope(null);
    };
  }, [pending, scope]);
  const results = detect
    ? inbound.map((text) => {
        const entry = detection.get(text);
        return { inbound: true, text, lang: entry?.lang ?? null, failed: entry === null };
      })
    : [];
  const [remembered, remember] = useRememberedFanLanguage(accountId, fanId);
  const lost = detect && (pending ? timedOutScope === scope : detectionFailed(results));
  const settled = detect && !pending && !lost;
  const verdict = settled
    ? stickyFanLanguage(remembered, inbound.map((text) => ({ inbound: true, text, lang: detection.get(text)?.lang ?? null })))
    : null;
  const sticky = verdict ? verdict.language : remembered;
  const learned = verdict?.remember;
  useEffect(() => {
    if (learned && learned !== remembered) remember(learned);
  }, [learned, remembered, remember]);
  const failed = lost && !remembered;
  const language = detect && sticky !== "en" ? sticky : null;
  return { language, detecting: pending && !failed && !remembered, failed, translations };
}
