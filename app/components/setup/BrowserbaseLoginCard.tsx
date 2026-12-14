"use client";


import { accountSessionCaptured } from "@/lib/accountSession";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useRef } from "react";

import { relay, RelayError } from "@/lib/relay";
import { cellMode } from "@/lib/cellFlag";
import { refreshCellMap } from "@/lib/cellMap";
import { EditorFooter } from "@/components/ui/ifModal";
import { IfButton, IfHelp, IfInput, IfLabel } from "@/components/ui/infloww";
import {
  jobPath, RETRY_AFTER_MS, RETRY_LABEL, RETRY_MODE, stateText, TERMINAL, type RemoteLoginStatus, type RetryMode,
} from "@/components/setup/remoteLogin";
import {
  buildStartRequest, canStartLogin, computeSlowKey, INITIAL_LOGIN_CARD, isCardBusy, loginCardReducer,
} from "@/components/setup/remoteLoginCard";
import { OtpCodeForm } from "@/components/setup/RemoteLoginOtp";
import { useReportBusy } from "@/components/setup/useReportBusy";
import { BRAND_NAME } from "@/lib/brand";
import { DEFAULT_PLATFORM, PLATFORM_NAME, platformRow, type AccountPlatform, type PlatformRow } from "@/lib/platform";

export type { RemoteLoginStatus };

const BB_FORM_ID = "browser-login-form";
type PasswordRow = Exclude<PlatformRow, { loginDefault: "consent" }>;

const LOGIN_ID: Record<PasswordRow["key"], { label: string; type: "email" | "text" }> = {
  onlyfans: { label: "email", type: "email" },
  fansly: { label: "username or email", type: "text" },
  privacy: { label: "email or CPF", type: "text" },
};

export const consentLine = (label: string) => `${label} links by consent, not a password.`;

const LOST = "the relay lost this login (it restarted, or the login expired). Try again.";
const isLost = (e: unknown) => e instanceof RelayError && e.status === 404;
export const POLL_GIVE_UP_MS = 30_000;
class PollGaveUp extends Error {}
const gaveUp = (e: unknown) => e instanceof PollGaveUp;

function attachedText(s: RemoteLoginStatus) {
  if (s.proxy === "infloww") return `The ${BRAND_NAME} proxy is attached for all later traffic.`;
  if (s.proxy === "custom") return `Proxy ${s.proxy_label} is attached for all later traffic.`;
  return "No proxy was attached.";
}

interface CardProps {
  onLinked?: (accountId: string) => void;
  initialNickname?: string;
  keepProxy?: boolean;
  active?: boolean;
  onBusy?: (running: boolean) => void;
  expectedAccountId?: string;
  cellAccountId?: string;
}

export default function BrowserbaseLoginCard({ platform = DEFAULT_PLATFORM, ...props }: CardProps & { platform?: AccountPlatform }) {
  const row = platformRow(platform);
  if (!row) return <IfHelp className="mt-0 text-[14px] leading-[22px]">{PLATFORM_NAME[platform]}</IfHelp>;
  if (row.loginDefault === "consent") return <IfHelp className="mt-0 text-[14px] leading-[22px]">{consentLine(row.label)}</IfHelp>;
  return <LoginCard {...props} row={row} />;
}

function LoginCard({
  onLinked, initialNickname = "", keepProxy = false, active = true, onBusy, row, expectedAccountId, cellAccountId,
}: CardProps & { row: PasswordRow }) {
  const platform = row.key;
  const site = row.label;
  const loginId = LOGIN_ID[platform];
  const isDefault = platform === DEFAULT_PLATFORM;
  const ids = isDefault ? "bb" : `bb-${platform}`;
  const formId = isDefault ? BB_FORM_ID : `${BB_FORM_ID}-${platform}`;
  const qc = useQueryClient();
  const [card, dispatch] = useReducer(loginCardReducer, INITIAL_LOGIN_CARD);
  const linkedRef = useRef<string | null>(null);
  const liveRef = useRef<HTMLDivElement | null>(null);
  const mountedRef = useRef(false);
  const runningAttemptRef = useRef<{ jobId: string; cellAccountId: string | undefined } | null>(null);
  const failingSinceRef = useRef<number | null>(null);
  const passRef = useRef("");
  const handoffJobRef = useRef<string | null>(null);

  const attempt = card.attempt;
  const jobId = attempt?.jobId ?? null;
  const route = attempt?.cellAccountId ?? card.movedTarget ?? cellAccountId;

  const startM = useMutation<{ job: RemoteLoginStatus; cellAccountId: string | undefined }, RelayError, string | void>({
    mutationFn: async (moved) => {
      const secret = moved ? passRef.current : card.password;
      const retainForIntake = cellMode() && !moved && !card.movedTarget && !cellAccountId && !expectedAccountId;
      passRef.current = retainForIntake ? secret : "";
      const req = buildStartRequest(card, {
        moved: moved || undefined,
        password: secret,
        defaultPlatform: isDefault,
        platform,
        expectedAccountId,
        cellAccountId,
        keepProxy,
        initialNickname,
      });
      const job = await relay.post<RemoteLoginStatus>("/admin/login/remote/start", req.body, { cellAccountId: req.cellAccountId });
      if (!mountedRef.current) {
        relay.post(`${jobPath(job.id)}/cancel`, undefined, { cellAccountId: req.cellAccountId }).catch(() => {});
      } else {
        runningAttemptRef.current = { jobId: job.id, cellAccountId: req.cellAccountId };
      }
      return { job, cellAccountId: req.cellAccountId };
    },
    onSuccess: ({ job, cellAccountId: cell }) => {
      failingSinceRef.current = null;
      dispatch({ type: "started", jobId: job.id, cellAccountId: cell });
    },
    onError: (e) => {
      passRef.current = "";
      dispatch({ type: "startFailed", message: e.message });
      onBusy?.(false);
    },
  });

  const statusQ = useQuery<RemoteLoginStatus>({
    queryKey: ["remote-login", jobId],
    queryFn: async () => {
      try {
        const s = await relay.get<RemoteLoginStatus>(jobPath(jobId!), { cellAccountId: route });
        failingSinceRef.current = null;
        return s;
      } catch (e) {
        if (isLost(e)) throw e;
        const since = (failingSinceRef.current ??= Date.now());
        throw Date.now() - since >= POLL_GIVE_UP_MS ? new PollGaveUp((e as Error).message) : e;
      }
    },
    enabled: !!jobId,
    retry: (n, e) => !isLost(e) && !gaveUp(e) && n < 3,
    // eslint-disable-next-line local/no-fixed-polling -- remote-login job has no SSE event; stops when the job ends
    refetchInterval: (q) => (isLost(q.state.error) || gaveUp(q.state.error) || (q.state.data && TERMINAL.has(q.state.data.state)) ? false : 1500),
  });
  const status = statusQ.data;
  const lost = isLost(statusQ.error);
  const stalled = gaveUp(statusQ.error);
  const readErr = statusQ.isError && !lost ? statusQ.error.message : null;
  const running = !!jobId && !lost && !(status && TERMINAL.has(status.state));

  useEffect(() => {
    runningAttemptRef.current = running && attempt ? attempt : null;
  }, [running, attempt]);
  useReportBusy(isCardBusy(card, { startPending: startM.isPending, running }), onBusy);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      passRef.current = "";
      // Nothing else could stop a job still running here; it would still link and bind an account.
      const activeAttempt = runningAttemptRef.current;
      if (activeAttempt) {
        relay.post(`${jobPath(activeAttempt.jobId)}/cancel`, undefined, { cellAccountId: activeAttempt.cellAccountId }).catch(() => {});
      }
    };
  }, []);

  const movedTo = status?.state === "error" ? status.moved_account_id ?? null : null;
  const movedReady = status?.moved_ready !== false;
  const moving = card.handoffTo !== null;
  const restartM = startM.mutate;
  useEffect(() => {
    if (!movedTo || !jobId || handoffJobRef.current === jobId) return;
    handoffJobRef.current = jobId;
    if (!movedReady) {
      passRef.current = "";
      dispatch({
        type: "handoffPaused",
        accountId: movedTo,
        message: "This creator is now in your agency, but its server is still updating access. Wait a few seconds, enter the password again, and click Try again.",
      });
      return;
    }
    if (!passRef.current) {
      dispatch({
        type: "handoffPaused",
        accountId: movedTo,
        message: "This creator is now in your agency. Enter the password again and click Try again to sign in on its server.",
      });
      return;
    }
    dispatch({ type: "handoffStarted", accountId: movedTo });
    const restart = () => { if (mountedRef.current) restartM(movedTo); };
    if (cellMode()) void refreshCellMap().then(restart, restart);
    else restart();
  }, [movedTo, movedReady, jobId, restartM]);

  useEffect(() => {
    if (lost || (status && TERMINAL.has(status.state) && !movedTo)) passRef.current = "";
  }, [lost, status, movedTo]);

  const finishLinked = (aid: string) => {
    for (const key of ["accounts", "proxies", "health-all"]) qc.invalidateQueries({ queryKey: [key] });
    onLinked?.(aid);
  };

  const activateM = useMutation<unknown, RelayError, string>({
    mutationFn: (aid) => relay.post(`/admin/accounts/${encodeURIComponent(aid)}/active`, { active: true }, { cellAccountId: aid }),
    onMutate: (aid) => dispatch({ type: "activationStarted", accountId: aid }),
    onSuccess: (_data, aid) => {
      dispatch({ type: "activationSucceeded", accountId: aid });
      finishLinked(aid);
    },
    onError: (e, aid) => {
      dispatch({ type: "activationFailed", accountId: aid, message: e.message });
    },
  });
  const activateMutate = activateM.mutate;

  const jobDone = status?.state === "done" && !!status.account_id;
  const needsActivation = jobDone && card.movedTarget === status!.account_id;
  const activating = needsActivation && card.activation.kind === "pending";
  const activationFailed = needsActivation && card.activation.kind === "failed" ? card.activation : null;
  const done = jobDone && (!needsActivation || card.activation.kind === "done");

  useEffect(() => {
    if (!jobDone || linkedRef.current === status!.id) return;
    linkedRef.current = status!.id;
    const aid = status!.account_id!;
    accountSessionCaptured(aid);
    if (card.movedTarget === aid) {
      activateMutate(aid);
    } else {
      for (const key of ["accounts", "proxies", "health-all"]) qc.invalidateQueries({ queryKey: [key] });
      onLinked?.(aid);
    }
  }, [jobDone, status, card.movedTarget, activateMutate, qc, onLinked]);

  const liveUrl = running ? status?.live_view_url ?? null : null;
  useEffect(() => {
    if (liveUrl) liveRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [liveUrl]);

  const retryLabel = running && status ? RETRY_LABEL[status.state] : undefined;
  const retryMode = running && status ? RETRY_MODE[status.state] : undefined;
  const slowKey = computeSlowKey(attempt, status, running);
  const retryM = useMutation<RemoteLoginStatus, RelayError, RetryMode>({
    mutationFn: (mode) => relay.post<RemoteLoginStatus>(`${jobPath(jobId!)}/retry`, { mode }, { cellAccountId: route }),
    onSuccess: (job) => qc.setQueryData(["remote-login", job.id], job),
  });
  const resetRetry = retryM.reset;
  useEffect(() => {
    resetRetry();
    if (!slowKey) return;
    const t = setTimeout(() => { resetRetry(); dispatch({ type: "slowElapsed", key: slowKey }); }, RETRY_AFTER_MS);
    return () => clearTimeout(t);
  }, [slowKey, resetRetry]);
  const slow = slowKey !== null && card.slowKey === slowKey;

  const resume = () => { failingSinceRef.current = null; void statusQ.refetch(); };
  const cancel = () => {
    passRef.current = "";
    if (!jobId) return;
    const stop = relay.post(`${jobPath(jobId)}/cancel`, undefined, { cellAccountId: route }).catch(() => {});
    if (stalled) void stop.then(resume);
  };

  const canStart = canStartLogin(card, { startPending: startM.isPending, running });
  const startLabel = startM.isPending ? "Starting browser…" : lost || (status && TERMINAL.has(status.state)) || card.movedTarget !== null ? "Try again" : "Start browser login";
  const showForm = !running && !done && !moving && !activating && !activationFailed;

  return (
    <div className="space-y-4">
      <IfHelp className="mt-0 text-[14px] leading-[22px]">
        {!row.bindsProxy ? `${site} traffic after login uses the server IP.` : keepProxy ? "Keeps its current proxy." : "Proxy assigned automatically (an account already on one keeps it). You can add yours after linking."}
      </IfHelp>

      {moving && <p role="status" className="text-fg text-sm">This creator is now in your agency. Signing in again on its own server…</p>}
      {activating && <p role="status" className="text-fg text-sm">Signed in. Switching the creator on…</p>}
      {activationFailed && (
        <div role="alert" className="space-y-2 text-err text-sm">
          <p className="whitespace-pre-wrap">
            Account {activationFailed.accountId} was linked, but couldn&apos;t be switched on ({activationFailed.error}). Try switching it on again.
          </p>
          <IfButton onClick={() => activateM.mutate(activationFailed.accountId)} disabled={activateM.isPending}>
            {activateM.isPending ? "Switching on…" : "Switch on creator"}
          </IfButton>
        </div>
      )}

      {showForm && (
        <form
          id={formId} className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (active && canStart) {
              dispatch({ type: "startSubmitted" });
              onBusy?.(true);
              startM.mutate();
            }
          }}
        >
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <IfLabel htmlFor={`${ids}-email`}>{`${site} ${loginId.label}`}</IfLabel>
              <IfInput
                id={`${ids}-email`} type={loginId.type} inputMode="email" autoCapitalize="none" autoCorrect="off" spellCheck={false}
                value={card.email} onChange={(e) => dispatch({ type: "setEmail", value: e.target.value })} autoComplete="off" placeholder="creator@example.com"
                className="w-full"
              />
            </div>
            <div>
              <IfLabel htmlFor={`${ids}-password`}>{site} password</IfLabel>
              <IfInput
                id={`${ids}-password`} type="password" value={card.password} onChange={(e) => dispatch({ type: "setPassword", value: e.target.value })}
                autoComplete="new-password" className="w-full"
              />
            </div>
            <IfHelp className="-mt-2 md:col-span-2">
              {cellMode()
                ? "The password is used only for this login (and once more if the creator moves to its own server) and is never stored."
                : "The password is sent once to start the login and is never stored."}
            </IfHelp>
          </div>

          {card.startError && <div role="alert" className="text-err text-sm whitespace-pre-wrap">{card.startError}</div>}
          {lost ? <div role="alert" className="text-err text-sm whitespace-pre-wrap">Login failed: {LOST}</div> : <>
            {status?.state === "error" && !status.moved_account_id && <div role="alert" className="text-err text-sm whitespace-pre-wrap">Login failed: {status.error}</div>}
            {status?.state === "cancelled" && <div className="text-muted text-sm">Login cancelled.</div>}
          </>}

          {active && (
            <EditorFooter>
              <IfButton type="submit" form={formId} variant="primary" disabled={!canStart}>{startLabel}</IfButton>
            </EditorFooter>
          )}
        </form>
      )}

      {running && (
        <div className="space-y-3 text-sm">
          <div className="flex items-start justify-between gap-3">
            <p role="status" className="text-fg">
              {status ? stateText(site)[status.state] ?? status.message : "Waiting for the login's first status…"}
            </p>
            <IfButton onClick={cancel}>Stop login</IfButton>
          </div>
          {readErr && (
            <div role="alert" className="space-y-2 text-err text-sm">
              <p className="whitespace-pre-wrap">
                {stalled
                  ? `Couldn't read this login's status for ${POLL_GIVE_UP_MS / 1000} seconds (${readErr}), so the card stopped checking. The login may still be running: try again, or stop it.`
                  : `Couldn't read this login's status (${readErr}). Still trying…`}
              </p>
              {stalled && <IfButton onClick={resume}>Try again</IfButton>}
            </div>
          )}
          {retryLabel && retryMode && slow && (
            <div className="space-y-1">
              <IfButton className="w-full md:w-auto" onClick={() => retryM.mutate(retryMode)} disabled={retryM.isPending}>
                {retryM.isPending ? "Working…" : retryLabel}
              </IfButton>
              {retryM.isError && <p role="alert" className="text-err text-xs">{retryM.error.message}</p>}
            </div>
          )}
          {status?.state === "otp" && <OtpCodeForm jobId={status.id} message={status.message} inputId={`${ids}-otp`} site={site} cellAccountId={route} />}
          {liveUrl ? (
            <div ref={liveRef} className="space-y-2">
              <a
                href={liveUrl} target="_blank" rel="noopener noreferrer"
                className="flex h-8 w-full items-center justify-center rounded-md border border-border px-[15px] text-[14px] text-fg hover:border-accent hover:text-accent md:inline-flex md:w-auto"
              >
                Open live view full screen
              </a>
              <iframe
                title="Browserbase live view"
                src={liveUrl}
                sandbox="allow-same-origin allow-scripts"
                allow="clipboard-read; clipboard-write"
                className="block w-full max-w-full aspect-[4/3] md:aspect-[16/10] border border-border rounded-lg bg-bg-elev-1"
              />
              <p className="text-[12px] text-muted">After solving it full screen, come back to this tab: the login finishes here.</p>
            </div>
          ) : (
            <p className="text-xs text-muted">The live view appears here once the browser is up.</p>
          )}
        </div>
      )}

      {done && status && (
        <div className="space-y-3 text-sm">
          <p className="text-ok">Account {status.account_id} added. {row.bindsProxy ? attachedText(status) : "Later traffic uses the server IP."}</p>
        </div>
      )}
    </div>
  );
}
