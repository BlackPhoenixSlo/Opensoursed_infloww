"use client";


import { memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { QueryObserver, useQuery, type QueryClient } from "@tanstack/react-query";
import { Languages, X } from "lucide-react";

import { useTranslationAllowed } from "@/lib/appliedSettings";
import type { FanId } from "@/lib/fanId";
import { LANGUAGES, languageName, useFanLanguage } from "@/lib/fanLanguage";
import { MP } from "@/lib/messagesPro";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { createDraftChannel, type DraftChannel } from "./ComposerInput";
import { SendRepliesSwitch } from "./HeaderTranslate";
import { initialOutboundDraft, outboundDraftReducer, outboundDraftStale } from "./outboundDraft";
import { SEND_TRANSLATE_TIMEOUT_MS } from "./outboundSend";

const DEBOUNCE_MS = 1200;

function translationQuery(accountId: string | null, target: string | null, texts: string[]) {
  return {
    queryKey: ["translate-out", accountId, target, texts],
    queryFn: ({ signal }: { signal: AbortSignal }) => {
      const deadline = new AbortController();
      const requestSignal = AbortSignal.any([signal, deadline.signal]);
      const fetchTranslations = async () => {
        const out: string[] = [];
        for (let offset = 0; offset < texts.length; offset += 100) {
          const batch = texts.slice(offset, offset + 100);
          const r = await relay.post<{ results: Array<{ text: string } | null> }>(
            "/admin/translate", { texts: batch, target, hint: "en" }, { accountId }, requestSignal,
          );
          requestSignal.throwIfAborted();
          batch.forEach((text, index) => {
            const translated = r.results?.[index]?.text;
            if (!translated) throw new Error("no translation");
            out.push(text.replace(/\S(?:[\s\S]*\S)?/, () => translated));
          });
        }
        return out;
      };
      let timer: ReturnType<typeof setTimeout>;
      const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          reject(new Error("translation timed out"));
          deadline.abort();
        }, SEND_TRANSLATE_TIMEOUT_MS);
      });
      return Promise.race([fetchTranslations(), timeout]).finally(() => clearTimeout(timer));
    },
    networkMode: "always" as const,
    staleTime: Infinity,
    retry: false as const,
  };
}

export function translateForSend(qc: QueryClient, accountId: string | null, target: string, texts: string[]): Promise<string[]> {
  const q = translationQuery(accountId, target, texts);
  const hold = new QueryObserver(qc, { ...q, enabled: false }).subscribe(() => {});
  return qc.fetchQuery(q).finally(hold);
}

export interface OutboundTranslation {
  available: boolean;
  open: boolean;
  toggle: () => void;
  target: string | null;
  setTarget: (code: string | null) => void;
  textSource: DraftChannel;
  translatedChannel: DraftChannel;
}

export function useOutboundTranslation(
  accountId: string | null,
  fanId: FanId | null,
  textSource: DraftChannel,
): OutboundTranslation {
  const allowed = useTranslationAllowed(accountId) === true;
  const available = fanId != null && allowed;
  const [target, setTarget] = useFanLanguage(accountId, fanId);
  const [open, setOpen] = useState(() => target != null);
  const toggle = useCallback(() => setOpen((v) => !v), []);
  const [translatedChannel] = useState(() => createDraftChannel(""));
  const isOpen = available && open;
  useLayoutEffect(() => {
    if (!isOpen) translatedChannel.emit("");
  }, [isOpen, translatedChannel]);
  return useMemo(() => ({
    available, open: isOpen, toggle, target, setTarget, textSource, translatedChannel,
  }), [available, isOpen, toggle, target, setTarget, textSource, translatedChannel]);
}

export function outboundTranslationKey(
  e: React.KeyboardEvent, t: OutboundTranslation, replace: (s: string) => void, send: (s: string) => void,
): boolean {
  if (!t.available) return false;
  if (e.altKey && !e.shiftKey && !e.ctrlKey && !e.metaKey && e.code === "KeyT") {
    e.preventDefault();
    t.toggle();
    return true;
  }
  if (!t.open) return false;
  const translated = t.translatedChannel.get() || null;
  // While the strip is open Ctrl+Enter never sends the untranslated draft.
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    if (translated) send(translated);
    return true;
  }
  if (translated && e.altKey && e.shiftKey && e.code === "KeyR") {
    e.preventDefault();
    replace(translated);
    return true;
  }
  return false;
}

export const OutboundTranslationStrip = memo(function OutboundTranslationStrip({
  t, onUse, onSend, canSend, formatted = false, detected = null, accountId,
}: {
  t: OutboundTranslation;
  onUse: (s: string) => void;
  onSend: (s: string, timeStamp?: number) => void;
  canSend: boolean;
  formatted?: boolean;
  detected?: string | null;
  accountId: string | null;
}) {
  useLayoutEffect(() => {
    if (!t.open) t.translatedChannel.emit("");
  }, [t.open, t.translatedChannel]);
  if (!t.open) return null;
  return (
    <OutboundTranslationStripBody
      t={t}
      onUse={onUse}
      onSend={onSend}
      canSend={canSend}
      formatted={formatted}
      detected={detected}
      accountId={accountId}
    />
  );
});

function OutboundTranslationStripBody({
  t, onUse, onSend, canSend, formatted = false, detected = null, accountId,
}: {
  t: OutboundTranslation;
  onUse: (s: string) => void;
  onSend: (s: string, timeStamp?: number) => void;
  canSend: boolean;
  formatted?: boolean;
  detected?: string | null;
  accountId: string | null;
}) {
  const selectId = useId();
  const previewTarget = t.target ?? detected;
  const on = t.available && t.open && !!previewTarget;
  const [draftState, dispatchDraft] = useReducer(
    outboundDraftReducer,
    null,
    () => initialOutboundDraft(t.textSource.get().trim()),
  );
  const draftStateRef = useRef(draftState);
  draftStateRef.current = draftState;
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const clear = () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
    if (!on) {
      clear();
      return;
    }
    const emitDraft = (action: Parameters<typeof outboundDraftReducer>[1]) => {
      const next = outboundDraftReducer(draftStateRef.current, action);
      if (next === draftStateRef.current) return;
      draftStateRef.current = next;
      dispatchDraft(action);
    };
    const schedule = (raw: string) => {
      const draft = raw.trim();
      clear();
      emitDraft({ type: "input", draft });
      if (!draft) return;
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        emitDraft({ type: "settle", draft });
      }, DEBOUNCE_MS);
    };
    const initial = t.textSource.get().trim();
    if (outboundDraftStale(draftStateRef.current, initial)) {
      if (initial) schedule(initial);
      else emitDraft({ type: "settle", draft: "" });
    }
    const unsub = t.textSource.subscribe(schedule);
    return () => {
      unsub();
      clear();
    };
  }, [on, t.textSource]);

  const { settled, dirty, hasDraft } = draftState;
  const q = useQuery({
    ...translationQuery(accountId, previewTarget, [settled]),
    enabled: on && !!settled && !dirty,
    select: (out) => out[0],
  });
  const current = on && hasDraft && !dirty && !!settled;
  const translated = current ? q.data ?? null : null;
  const translating = on && hasDraft && (dirty || q.isFetching);
  const failed = current && q.isError && !q.isFetching;

  useLayoutEffect(() => {
    t.translatedChannel.emit(translated ?? "");
  }, [t.translatedChannel, translated]);
  useEffect(() => () => { t.translatedChannel.emit(""); }, [t.translatedChannel]);

  return (
    <section
      aria-label="Translate my message"
      className={cn(MP.ours.Composer.notice, "flex flex-wrap items-center border-border bg-bg-elev-1 text-fg")}
    >
      <Languages aria-hidden className="size-3.5 shrink-0 text-fg-dim" />
      <label htmlFor={selectId} className="shrink-0 text-fg-dim">Translate into</label>
      <select
        id={selectId}
        value={t.target ?? ""}
        onChange={(e) => t.setTarget(e.target.value || null)}
        className="shrink-0 bg-transparent border border-border rounded px-1"
      >
        <option value="">{detected ? `${languageName(detected)} (detected)` : "Choose the Fan's language"}</option>
        {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
      </select>
      <span className="flex-1 min-w-0 truncate" title={translated ?? undefined}>
        {translated ?? (translating ? "Translating…" : failed ? (
          <>
            <span role="status" className="text-fg-dim">Translation failed. </span>
            <button type="button" onClick={() => void q.refetch()} className="text-[var(--inf-accent-text,var(--color-accent))]">
              Retry
            </button>
          </>
        ) : "")}
      </span>
      <button
        type="button"
        disabled={!translated}
        onClick={() => translated && onUse(translated)}
        title="Replace the message with the translation (Shift+Alt+R)"
        className="shrink-0 text-[var(--inf-accent-text,var(--color-accent))] disabled:text-fg-dim disabled:cursor-not-allowed"
      >
        Use translation
      </button>
      <button
        type="button"
        disabled={!translated || !canSend}
        onClick={(e) => translated && onSend(translated, e.timeStamp)}
        title="Send the translation (Ctrl+Enter)"
        className="shrink-0 text-[var(--inf-accent-text,var(--color-accent))] disabled:text-fg-dim disabled:cursor-not-allowed"
      >
        Send translation
      </button>
      <button type="button" onClick={t.toggle} aria-label="Close translation" title="Close (Alt+T)" className="shrink-0 text-fg-dim hover:text-fg">
        <X aria-hidden className="size-3.5" />
      </button>
      {accountId && <SendRepliesSwitch accountId={accountId} compact />}
      {formatted && (
        <span data-translation-plain="" className="basis-full text-fg-dim">
          The translation is plain text: Use or Send translation drops the formatting.
        </span>
      )}
    </section>
  );
}
