"use client";


import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Copy, Link2, Timer } from "lucide-react";
import { useEffect, useReducer, useRef, useState } from "react";

import { fmtPrice } from "@/lib/format";
import { RelayError } from "@/lib/relay";
import {
  useAddApplicant, useEndShift, useFinalizeHiring, useHiring, useHiringLinkActions, useHiringLinks, useRealChats, useRealReview, useShift,
  useStartHiring, useStartShift, useTrainingCreators, type HiringLink, type Session,
} from "@/lib/training";
import { cn } from "@/lib/utils";
import { TrainingCoach } from "./TrainingCoach";
import { tutorialEvent } from "./Tutorial";
import {
  buildLinkPayload, buildReviewPayload, canAddApplicant, hiringReducer, INITIAL_HIRING, INITIAL_LINK, INITIAL_REVIEW,
  INITIAL_SHIFT, linkReducer, reviewReducer, shiftReducer,
} from "./standOutForms";
import { band } from "./thread";
import s from "./training.module.css";

const go = (router: ReturnType<typeof useRouter>, id: number | string) => router.push(`/training?session=${encodeURIComponent(String(id))}`);

export function ShiftStart() {
  const router = useRouter();
  const start = useStartShift();
  const [form, dispatch] = useReducer(shiftReducer, INITIAL_SHIFT);
  return (
    <div className={s.shiftBox}>
      <div>
        <p className={s.shiftTitle}>Practise a shift</p>
        <p className={s.stepSub} style={{ marginLeft: 0 }}>Several fans write at once and the clock runs. Every chat is scored when time is up.</p>
      </div>
      <span className="flex flex-wrap items-center gap-2">
        <select aria-label="Fans in the shift" className={s.filterSelect} value={form.fans} onChange={(e) => dispatch({ type: "fans", value: Number(e.target.value) })}>
          {[2, 3, 4].map((n) => <option key={n} value={n}>{n} fans</option>)}
        </select>
        <select aria-label="Shift length" className={s.filterSelect} value={form.minutes} onChange={(e) => dispatch({ type: "minutes", value: Number(e.target.value) })}>
          {[5, 10, 15, 20, 30].map((n) => <option key={n} value={n}>{n} minutes</option>)}
        </select>
        <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} disabled={start.isPending}
          onClick={() => start.mutate(form, { onSuccess: (r) => go(router, r.sessions[0]) })}>
          {start.isPending ? "Starting…" : "Start Shift"}
        </button>
      </span>
      {start.error && <p role="alert" className={s.alertText}>{start.error.message}</p>}
    </div>
  );
}

function left(endsAt: string, now: number) {
  return Math.max(0, Math.round((Date.parse(endsAt) - now) / 1000));
}

export function ShiftClock({ session, onFinish }: { session: Session; onFinish?: () => void }) {
  const router = useRouter();
  const end = useEndShift();
  const [now, setNow] = useState(() => Date.now());
  const fired = useRef(false);
  const shift = session.shift!;
  const secs = left(shift.ends_at, now);
  const mine = session.mine !== false;
  useEffect(() => {
    // eslint-disable-next-line local/no-fixed-polling -- a visible countdown, one tick a second, stops at zero
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (secs > 0 || !mine || fired.current || session.status !== "active") return;
    fired.current = true;
    if (onFinish) onFinish();
    else end.mutate(shift.id, { onSuccess: () => router.push(`/training?shift=${encodeURIComponent(shift.id)}`) });
  }, [secs, mine, session.status, shift.id, end, router, onFinish]);
  const mm = String(Math.floor(secs / 60)).padStart(2, "0"), ss = String(secs % 60).padStart(2, "0");
  return (
    <p role="timer" aria-label={`${session.hiring ? "Hiring test" : "Shift"}: ${mm}:${ss} left`}
      className={cn("flex items-center gap-2 border-b border-[var(--inf-rule,var(--color-border))] px-5 py-2 text-[13px]",
        secs <= 60 ? "bg-err/10 text-err" : "bg-[var(--inf-card,var(--color-bg-elev-1))]")}>
      <Timer aria-hidden className="size-4" />
      <strong>{session.hiring ? "Hiring test" : "Shift"}</strong>
      <span className="tabular-nums">{secs > 0 ? `${mm}:${ss} left` : "Time is up"}</span>
      {mine && session.status === "active" && (
        <button type="button" className="ml-auto text-[12px] font-medium text-[var(--inf-accent-text,var(--color-accent))] hover:underline"
          disabled={end.isPending}
          onClick={() => (onFinish ? onFinish() : end.mutate(shift.id, { onSuccess: () => router.push(`/training?shift=${encodeURIComponent(shift.id)}`) }))}>
          {end.isPending ? "Scoring…" : session.hiring ? "Finish Test" : "End Shift"}
        </button>
      )}
    </p>
  );
}

export function ShiftSummaryView({ shiftId }: { shiftId: string }) {
  const q = useShift(shiftId);
  const r = q.data;
  return (
    <div className={s.page}>
      <Link href="/training" className={s.backLink}><ArrowLeft aria-hidden />Training</Link>
      {q.isError ? <p role="alert" className={s.alertText}>{q.error.message}</p> : !r ? (
        <p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p>
      ) : (
        <>
          <h1 className={s.panelTitle} style={{ marginTop: 18 }}>{r.chats.length === 1 ? "Hiring test" : "Shift"} results</h1>
          <dl className={s.statRow}>
            <div><dt>Chats</dt><dd>{r.chats.length}</dd></div>
            <div><dt>Average score</dt><dd>{r.average ?? "–"}</dd></div>
            <div><dt>Simulated sales</dt><dd>{fmtPrice(r.earned_cents)}</dd></div>
          </dl>
          <section className={s.panel}>
            <ul className={s.teamList} aria-label="Shift chats">
              {r.chats.map((c) => (
                <li key={c.id} className={s.teamRow}>
                  <Link href={`/training?session=${c.id}`} className={s.teamName}>{c.fan_name ?? "Fan"}<span className={s.teamRole}>{c.fan_type.replace(/_/g, " ")}</span></Link>
                  <span className="flex items-center gap-2">
                    {c.earned_cents != null && <span className={s.teamRole}>{fmtPrice(c.earned_cents)}</span>}
                    {c.score != null ? <span className={cn(s.scoreBadge, s[`band_${band(c.score)}`])}>{c.score}</span>
                      : <span className={s.liveTag}>{c.status}</span>}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}

export function YourHiringTest() {
  const router = useRouter();
  const q = useHiring(true);
  const start = useStartHiring();
  const mine = q.data?.applicants?.[0];
  if (!mine || mine.status === "done") return null;
  return (
    <section className={s.continue} aria-labelledby="training-hiring">
      <h2 id="training-hiring" className={s.sectionTitle}>Your hiring test</h2>
      <div className={s.shiftBox}>
        <p className={s.stepSub} style={{ marginLeft: 0 }}>
          One chat with a fan, {q.data?.minutes ?? 15} minutes on the clock. Chat as the creator: build a connection and sell
          when he is ready. No hints. Start when you are ready; it can only be taken once.
        </p>
        {mine.status === "in progress" && mine.session_id ? (
          <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} onClick={() => go(router, mine.session_id!)}>Resume Test</button>
        ) : (
          <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} disabled={start.isPending}
            onClick={() => start.mutate(undefined, { onSuccess: (r) => go(router, r.id) })}>{start.isPending ? "Starting…" : "Start Test"}</button>
        )}
        {start.error && <p role="alert" className={s.alertText}>{start.error.message}</p>}
      </div>
    </section>
  );
}

export function HiringPanel({ owner }: { owner: boolean }) {
  const q = useHiring(true);
  const add = useAddApplicant();
  const finalize = useFinalizeHiring();
  const [form, dispatch] = useReducer(hiringReducer, INITIAL_HIRING);
  const { login } = form;
  const rows = q.data?.applicants ?? [];
  const hasExpired = rows.some((a) => a.expired);
  return (
    <section className={cn(s.panel, s.recent)} aria-labelledby="training-hiring-panel">
      <h2 id="training-hiring-panel" className={s.panelTitle}>Hiring test</h2>
      <p className={s.stepSub} style={{ marginLeft: 0 }}>
        Every applicant gets the same {q.data?.minutes ?? 15}-minute chat (an open chat with a big spender, normal difficulty,
        no meter, no hints), so their scores compare. Their login only opens Training.
      </p>
      {owner && (
        <form className="mt-3 flex flex-wrap items-center gap-2" onSubmit={(e) => {
          e.preventDefault();
          const n = form.name.trim();
          if (canAddApplicant(form)) add.mutate(n, { onSuccess: (l) => dispatch({ type: "added", login: { name: n, ...l } }) });
        }}>
          <input aria-label="Applicant name" className={s.filterSelect} value={form.name} maxLength={64} onChange={(e) => dispatch({ type: "name", value: e.target.value })} placeholder="Applicant name" />
          <button type="submit" className={cn(s.btn, s.btnBlue, s.btnSm)} disabled={!canAddApplicant(form) || add.isPending}>{add.isPending ? "Adding…" : "Add Applicant"}</button>
        </form>
      )}
      {(add.error || finalize.error) && <p role="alert" className={s.alertText}>{(add.error || finalize.error)?.message}</p>}
      {hasExpired && (
        <div className="mt-3 flex items-center gap-2">
          <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} disabled={finalize.isPending} onClick={() => finalize.mutate()}>
            {finalize.isPending ? "Scoring expired…" : "Score Expired Tests"}
          </button>
        </div>
      )}
      <HiringLinks />
      {login && (
        <div role="status" className={s.loginCard}>
          <p className="m-0 font-semibold">Login for {login.name}: hand it over now (the password isn’t shown again)</p>
          <p className="m-0 mt-1">Username <code>{login.username}</code> · Password <code>{login.password}</code></p>
          <p className="m-0 mt-1 text-[12px]">They sign in on the chatter login page and find the test on Training.</p>
        </div>
      )}
      {rows.length === 0 ? <p className={s.emptyText}>No applicants yet.</p> : (
        <div className={s.tableWrap}>
          <table className={s.teamTable} aria-label="Applicants">
            <thead><tr><th>Applicant</th><th>Status</th><th>Score</th><th>Sales</th><th /></tr></thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.id}>
                  <td>
                    {a.name}
                    {a.via && <span className={s.teamRole}> · via link{a.contact ? ` · ${a.contact}` : ""}</span>}
                  </td>
                  <td>{a.status}</td>
                  <td>{a.score != null ? <span className={cn(s.scoreBadge, s[`band_${band(a.score)}`])}>{a.score}</span> : "–"}</td>
                  <td>{a.earned_cents != null ? fmtPrice(a.earned_cents) : "–"}</td>
                  <td>{a.session_id && <Link href={`/training?session=${a.session_id}`} className={s.teamRole}>Open chat</Link>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

const LINK_STATUS: Record<HiringLink["status"], string> = { open: "Open", full: "Full", expired: "Expired", revoked: "Off" };

export function HiringLinks() {
  const q = useHiringLinks(true);
  const { create, revoke } = useHiringLinkActions();
  const [form, dispatch] = useReducer(linkReducer, INITIAL_LINK);
  const [copied, setCopied] = useState<string | null>(null);
  const links = q.data?.links ?? [];
  const url = (l: HiringLink) => `${typeof window === "undefined" ? "" : window.location.origin}${l.path}`;
  const copy = (l: HiringLink) => {
    void navigator.clipboard?.writeText(url(l)).then(() => setCopied(l.id), () => setCopied(null));
  };
  return (
    <div className="mt-5" aria-labelledby="training-hiring-links">
      <h3 id="training-hiring-links" className={s.editorLabel}>Public link</h3>
      <p className={s.sheetHint}>
        Anyone with the link takes the test without a login: they type their name and how to reach them, and their score
        lands here. A link works for {q.data?.days ?? 7} days and for the number of applicants you set; switch it off any time.
      </p>
      <form data-tour="make-link" className="mt-2 flex flex-wrap items-center gap-2" onSubmit={(e) => {
        e.preventDefault();
        create.mutate(buildLinkPayload(form), { onSuccess: () => { dispatch({ type: "made" }); tutorialEvent("link-made"); } });
      }}>
        <input aria-label="Link name" className={s.filterSelect} value={form.label} maxLength={80} onChange={(e) => dispatch({ type: "label", value: e.target.value })} placeholder="Name (e.g. December chatters)" />
        <label className="flex items-center gap-1.5 text-[13px]">
          Up to
          <input aria-label="Most applicants" type="number" min={1} max={q.data?.max_starts ?? 100} className={cn(s.filterSelect, "w-[72px]")}
            value={form.max} onChange={(e) => dispatch({ type: "max", value: Number(e.target.value), cap: q.data?.max_starts ?? 100 })} />
          applicants
        </label>
        <button type="submit" className={cn(s.btn, s.btnBlue, s.btnSm)} disabled={create.isPending}>
          <Link2 aria-hidden />{create.isPending ? "Making…" : "Make Link"}
        </button>
      </form>
      {(create.error || revoke.error) && <p role="alert" className={s.alertText}>{(create.error || revoke.error)?.message}</p>}
      {links.length > 0 && (
        <ul className={cn(s.teamList, "mt-3")} aria-label="Hiring links">
          {links.map((l) => (
            <li key={l.id} className={s.teamRow}>
              <span className={s.teamName}>
                {l.label || "Hiring link"}
                <span className={s.teamRole}>{LINK_STATUS[l.status]} · {l.starts} of {l.max_starts} used · until {new Date(l.expires_at).toLocaleDateString()}</span>
              </span>
              <span className="flex items-center gap-1.5">
                {l.status === "open" && (
                  <button type="button" data-tour="copy-link" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => copy(l)} aria-label={`Copy link ${l.label || l.id}`}>
                    <Copy aria-hidden />{copied === l.id ? "Copied" : "Copy Link"}
                  </button>
                )}
                {(l.status === "open" || l.status === "full") && (
                  <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} disabled={revoke.isPending} onClick={() => revoke.mutate(l.id)}>Switch Off</button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const realChatError = (e: Error) =>
  e instanceof RelayError && e.status === 403 ? "Coaching a real chat isn’t available here." : e.message;

export function RealReviewView() {
  const [form, dispatch] = useReducer(reviewReducer, INITIAL_REVIEW);
  const { account, fan } = form;
  const payload = buildReviewPayload(form);
  const creators = useTrainingCreators();
  const list = useRealChats(account);
  const review = useRealReview();
  const accounts = creators.data?.accounts ?? [];
  const fans = list.data?.fans ?? [];
  const error = creators.error ?? list.error ?? review.error;
  const rep = review.data?.coach;
  return (
    <div className={s.page}>
      <Link href="/training" className={s.backLink}><ArrowLeft aria-hidden />Training</Link>
      <h1 className={s.panelTitle} style={{ marginTop: 18 }}>Coach a real chat</h1>
      <p className={s.stepSub} style={{ marginLeft: 0 }}>
        Pick one of your Creators and a fan. Training reads the chatter’s side the way it reads a practice chat: how he
        warmed or cooled, the turning points, and a better reply for each drop. Nothing is sent to the fan or saved in
        Training; analysis uses your agency’s configured AI provider.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <select aria-label="Creator" className={s.filterSelect} value={account ?? ""} onChange={(e) => { dispatch({ type: "account", id: e.target.value || null }); review.reset(); }}>
          <option value="">Pick a Creator</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        {account && (
          <select aria-label="Fan" className={s.filterSelect} value={fan} onChange={(e) => { dispatch({ type: "fan", id: e.target.value }); review.reset(); }}>
            <option value="">Pick a fan ({fans.length} recent chats)</option>
            {fans.map((f) => <option key={f.fan_id} value={f.fan_id}>{f.name} · {f.lines} messages</option>)}
          </select>
        )}
        <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} disabled={!payload || review.isPending}
          onClick={() => payload && review.mutate(payload)}>
          {review.isPending ? "Reading the chat…" : "Build Report"}
        </button>
      </div>
      {error && <p role="alert" className={s.alertText}>{realChatError(error)}</p>}
      {rep && (
        <section className={s.panel} style={{ marginTop: 20 }} aria-label="Real chat report">
          <dl className={s.statRow}>
            <div><dt>Turns read</dt><dd>{rep.turns_read}</dd></div>
            <div><dt>Sets sent</dt><dd>{rep.sets_sent}</dd></div>
            <div><dt>Sets bought</dt><dd>{rep.sets_bought}</dd></div>
            <div><dt>Sold</dt><dd>{fmtPrice(rep.money.you_cents)}</dd></div>
          </dl>
          <TrainingCoach coach={rep} onJump={() => undefined} />
        </section>
      )}
    </div>
  );
}
