"use client";


import { useEffect, useId, useReducer, useRef, useState } from "react";
import { QueryObserver, useQuery, type QueryClient } from "@tanstack/react-query";
import { Languages, X } from "lucide-react";

import { useTranslationAllowed } from "@/lib/appliedSettings";
import type { FanId } from "@/lib/fanId";
import { LANGUAGES, languageName, useFanLanguage } from "@/lib/fanLanguage";
import { MP } from "@/lib/messagesPro";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import type { DraftChannel } from "./ComposerInput";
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
  translated: string | null;
  translating: boolean;
  failed: boolean;
  retry: () => void;
}

export function useOutboundTranslation(
  accountId: string | null,
  fanId: FanId | null,
  textSource: DraftChannel,
  detected: string | null,
): OutboundTranslation {
  const allowed = useTranslationAllowed(accountId) === true;
  const available = fanId != null && allowed;
  const [target, setTarget] = useFanLanguage(accountId, fanId);
  const [open, setOpen] = useState(() => target != null);
  const toggle = () => setOpen((v) => !v);

  const previewTarget = target ?? detected;
  const on = available && open && !!previewTarget;
  const [draftState, dispatchDraft] = useReducer(outboundDraftReducer, null, () => initialOutboundDraft(textSource.get().trim()));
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
    const schedule = (raw: string) => {
      const draft = raw.trim();
      clear();
      dispatchDraft({ type: "input", draft });
      if (!draft) return;
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        dispatchDraft({ type: "settle", draft });
      }, DEBOUNCE_MS);
    };
    const initial = textSource.get().trim();
    if (outboundDraftStale(draftState, initial)) {
      if (initial) schedule(initial);
      else dispatchDraft({ type: "settle", draft: "" });
    }
    const unsub = textSource.subscribe(schedule);
    return () => {
      unsub();
      clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- draftState is read only to reconcile when `on` flips true
  }, [on, textSource]);

  const { settled, dirty, hasDraft } = draftState;
  const q = useQuery({
    ...translationQuery(accountId, previewTarget, [settled]),
    enabled: on && !!settled && !dirty,
    select: (out) => out[0],
  });
  const current = on && hasDraft && !dirty && !!settled;
  return {
    available, open: available && open, toggle, target, setTarget,
    translated: current ? q.data ?? null : null,
    translating: on && hasDraft && (dirty || q.isFetching),
    failed: current && q.isError && !q.isFetching,
    retry: () => void q.refetch(),
  };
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
  // While the strip is open Ctrl+Enter never sends the untranslated draft.
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    if (t.translated) send(t.translated);
    return true;
  }
  if (t.translated && e.altKey && e.shiftKey && e.code === "KeyR") {
    e.preventDefault();
    replace(t.translated);
    return true;
  }
  return false;
}

export function OutboundTranslationStrip({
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
  if (!t.open) return null;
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
      <span className="flex-1 min-w-0 truncate" title={t.translated ?? undefined}>
        {t.translated ?? (t.translating ? "Translating…" : t.failed ? (
          <>
            <span role="status" className="text-fg-dim">Translation failed. </span>
            <button type="button" onClick={t.retry} className="text-[var(--inf-accent-text,var(--color-accent))]">
              Retry
            </button>
          </>
        ) : "")}
      </span>
      <button
        type="button"
        disabled={!t.translated}
        onClick={() => t.translated && onUse(t.translated)}
        title="Replace the message with the translation (Shift+Alt+R)"
        className="shrink-0 text-[var(--inf-accent-text,var(--color-accent))] disabled:text-fg-dim disabled:cursor-not-allowed"
      >
        Use translation
      </button>
      <button
        type="button"
        disabled={!t.translated || !canSend}
        onClick={(e) => t.translated && onSend(t.translated, e.timeStamp)}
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
