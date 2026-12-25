"use client";

import Link from "next/link";
import { useEffect, useReducer, useRef } from "react";

import { consentLine } from "@/components/setup/BrowserbaseLoginCard";
import { toast } from "@/components/setup/creatorFlow";
import {
  canStart, errorText, initialConnect, markConsentWindow, NOT_CONFIGURED, POLL_TIMEOUT_MS, pollDelay, pollTimeout, reduce, saveLinkContext,
  type LinkContext, type LinkPoll, type Resume,
} from "@/components/setup/fanvueConnect";
import { useReportBusy } from "@/components/setup/useReportBusy";
import { IfButton, IfHelp } from "@/components/ui/infloww";
import { relay, RelayError } from "@/lib/relay";
import { iosStandalone } from "@/lib/webPush";

export const KEYS_PAGE = "/settings/system";
const START_PATH = "/admin/fanvue/link/start";
const WINDOW_CHECK_MS = 500;
const linkPath = (id: string) => `/admin/fanvue/link/${encodeURIComponent(id)}`;

function startReason(e: unknown): string {
  const detail = e instanceof RelayError ? (e.body as { detail?: unknown } | null)?.detail : null;
  const d = detail && typeof detail === "object" ? detail as { state?: unknown; message?: unknown; error?: unknown } : null;
  if (d?.state === NOT_CONFIGURED) return NOT_CONFIGURED;
  const said = [d?.message, d?.error, detail].find((x): x is string => typeof x === "string" && !!x.trim());
  return said ?? ((e as Error)?.message || "start_failed");
}

export default function FanvueConnectCard({ onLinked, expectedAccountId, onBusy, resume, context, onResumeUsed }: {
  onLinked?: (accountId: string) => void;
  onResumeUsed?: () => void;
  expectedAccountId?: string;
  onBusy?: (busy: boolean) => void;
  resume?: Resume;
  context?: LinkContext;
}) {
  const [state, dispatch] = useReducer(reduce, resume, (r) => initialConnect(r, Date.now()));
  const handed = useRef(false);
  const win = useRef<Window | null>(null);
  const attempt = useRef(0);
  const starting = useRef(false);
  const startAbort = useRef<AbortController | null>(null);
  useEffect(() => () => {
    attempt.current += 1;
    startAbort.current?.abort();
    win.current?.close();
  }, []);
  useReportBusy(state.kind === "starting" || state.kind === "awaiting", onBusy);

  useEffect(() => {
    if (state.kind === "starting" || state.kind === "awaiting") return;
    win.current?.close();
    win.current = null;
  }, [state.kind]);

  const watching = state.kind === "awaiting" && !state.windowClosed ? state.linkId : null;
  useEffect(() => {
    if (watching === null) return;
    const t = setInterval(() => { if (win.current?.closed) dispatch({ type: "windowClosed", linkId: watching }); }, WINDOW_CHECK_MS);
    return () => clearInterval(t);
  }, [watching]);

  useEffect(() => {
    const delay = pollDelay(state);
    if (state.kind !== "awaiting" || delay === null) return;
    const { linkId } = state;
    let live = true;
    const abort = new AbortController();
    let stall: ReturnType<typeof setTimeout> | undefined;
    const t = setTimeout(() => {
      stall = setTimeout(() => abort.abort(), pollTimeout(state, Date.now()));
      relay.get<LinkPoll>(linkPath(linkId), undefined, abort.signal).finally(() => clearTimeout(stall)).then(
        (result) => { if (live) dispatch({ type: "poll", linkId, result, now: Date.now() }); },
        (e: unknown) => { if (live) dispatch({ type: "pollFailed", linkId, status: e instanceof RelayError ? e.status : 0, now: Date.now() }); },
      );
    }, delay);
    return () => { live = false; clearTimeout(t); clearTimeout(stall); abort.abort(); };
  }, [state]);

  useEffect(() => {
    if (state.kind !== "linked" || handed.current) return;
    handed.current = true;
    if (state.warning) toast(`Fanvue linked, with a warning: ${state.warning}`, "err");
    onLinked?.(state.accountId);
  }, [state, onLinked]);

  const connect = () => {
    if (starting.current || !canStart(state)) return;
    starting.current = true;
    onResumeUsed?.();
    win.current?.close();
    const popup = iosStandalone() ? null : window.open("about:blank", "_blank");
    if (popup) {
      popup.opener = null;
      markConsentWindow(popup);
    }
    win.current = popup;
    const mine = ++attempt.current;
    dispatch({ type: "start" });
    const abort = new AbortController();
    startAbort.current = abort;
    const stall = setTimeout(() => abort.abort(), POLL_TIMEOUT_MS);
    relay.post<{ link_id: string; authorize_url: string }>(
      START_PATH, expectedAccountId === undefined ? {} : { expected_account_id: expectedAccountId },
      expectedAccountId === undefined ? undefined : { cellAccountId: expectedAccountId }, abort.signal,
    ).finally(() => clearTimeout(stall)).then((r) => {
      if (mine !== attempt.current) return;
      if (popup?.closed) {
        dispatch({ type: "started", linkId: r.link_id, closed: true, now: Date.now() });
        return;
      }
      if (popup) {
        popup.location.href = r.authorize_url;
      } else {
        if (context) saveLinkContext(r.link_id, context);
        window.location.assign(r.authorize_url);
      }
      dispatch({ type: "started", linkId: r.link_id, now: Date.now() });
    }).catch((e: unknown) => {
      if (mine !== attempt.current) return;
      dispatch({ type: "error", reason: abort.signal.aborted ? "start_timeout" : startReason(e) });
    }).finally(() => {
      if (mine !== attempt.current) return;
      starting.current = false;
      startAbort.current = null;
    });
  };

  const startOver = () => {
    attempt.current += 1;
    starting.current = false;
    dispatch({ type: "reset" });
    onResumeUsed?.();
  };

  return (
    <div className="space-y-3">
      <IfHelp className="mt-0 text-[14px] leading-[22px]">{consentLine("Fanvue")}</IfHelp>
      <div className="flex flex-wrap items-center gap-3">
        <IfButton variant="primary" size="lg" disabled={!canStart(state)} onClick={connect}>Connect with Fanvue</IfButton>
        {state.kind === "awaiting" && <IfButton variant="link" onClick={startOver}>Start over</IfButton>}
      </div>
      {state.kind === "starting" && <p className="text-sm text-muted">Opening Fanvue…</p>}
      {state.kind === "awaiting" && <p className="text-sm text-muted">Approve on Fanvue&apos;s page, then come back here.</p>}
      {state.kind === "not_configured" && (
        <p role="alert" className="text-sm text-err">
          <span>Fanvue app not configured.</span>{" "}
          <Link href={KEYS_PAGE} className="text-accent hover:text-accent-hover">Setup → Keys</Link>
        </p>
      )}
      {state.kind === "error" && <p role="alert" className="text-sm text-err">{errorText(state.reason)}</p>}
    </div>
  );
}
