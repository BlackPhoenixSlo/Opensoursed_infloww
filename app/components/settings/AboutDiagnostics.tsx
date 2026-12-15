"use client";

import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { ErrorRows, type ErrorGroup } from "@/components/settings/ErrorsSection";
import { IF_BTN, LoadError, Section } from "@/components/settings/SettingsPanel";
import { THROUGHPUT_WINDOWS, ThroughputRows, type Throughput } from "@/components/settings/ThroughputSection";
import { MissingCells } from "@/components/ui/MissingCells";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { relay, RelayError } from "@/lib/relay";

const PATH = "/auth/system-diagnostics";

interface Snapshot {
  parts: { cell: string | null; throughput: Throughput; errors: ErrorGroup[] }[];
  missing: string[];
}

function PasswordForm({ onUnlocked }: { onUnlocked: () => void }) {
  const [status, setStatus] = useState<"idle" | "pending" | Error>("idle");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const password = new FormData(form).get("password");
    form.reset();
    setStatus("pending");
    try {
      await relay.post(PATH, { password });
      setStatus("idle");
      onUnlocked();
    } catch (error) {
      setStatus(error instanceof Error ? error : new Error("Could not unlock diagnostics."));
    }
  }

  return (
    <form className="flex flex-col items-start gap-2" onSubmit={(event) => void submit(event)}>
      <label htmlFor="diagnostics-password">Admin password</label>
      <div className="flex w-full flex-wrap gap-2">
        <input id="diagnostics-password" name="password" type="password" autoComplete="off"
               required maxLength={512} className="h-8 min-w-0 flex-1 rounded border border-[var(--if-line)] bg-[var(--if-bg)] px-2" />
        <button className={IF_BTN} type="submit" disabled={status === "pending"}>Unlock</button>
      </div>
      <LoadError error={status instanceof Error ? status : null} />
    </form>
  );
}

function Diagnostics() {
  const [view, setView] = useState<"Throughput" | "Errors">("Throughput");
  const [hours, setHours] = useState(1);
  const q = useQuery({
    queryKey: ["about-system-diagnostics", hours],
    queryFn: ({ signal }) => relay.get<Snapshot>(`${PATH}?hours=${hours}`, undefined, signal),
    refetchInterval: 60_000,
    gcTime: 0,
    meta: { persist: false },
    retry: false,
  });
  if (q.error instanceof RelayError && q.error.status === 403) {
    return <PasswordForm onUnlocked={() => void q.refetch()} />;
  }
  const parts = q.error ? [] : q.data?.parts ?? [];

  return (
    <>
      <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Dashboard">
        {(["Throughput", "Errors"] as const).map((label) => (
          <button key={label} type="button" className={IF_BTN} aria-pressed={view === label}
                  onClick={() => setView(label)}>{label}</button>
        ))}
        <button type="button" className={IF_BTN} onClick={() => void q.refetch()} disabled={q.isFetching}>Refresh</button>
      </div>
      <LoadError error={q.error} />
      {q.isPending && <p role="status">Loading diagnostics…</p>}
      <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
      <Section title={view}>
        {view === "Throughput" ? (
          <>
            <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Time range">
              {THROUGHPUT_WINDOWS.map((window) => (
                <button key={window.hours} type="button" className={IF_BTN} aria-pressed={hours === window.hours}
                        onClick={() => setHours(window.hours)}>{window.label}</button>
              ))}
            </div>
            <ThroughputRows parts={parts.map(({ cell, throughput }) => ({ cell, value: throughput }))} />
          </>
        ) : <ErrorRows parts={parts.map(({ cell, errors }) => ({ cell, value: { list: errors } }))} />}
      </Section>
    </>
  );
}

export default function AboutDiagnostics() {
  const userCtx = useOptionalUser();
  const chatterCtx = useOptionalChatter();
  const [phase, setPhase] = useState<"closed" | "locked" | "unlocked">("closed");
  if (chatterCtx?.chatter && !userCtx?.user) return null;
  return (
    <div className="mt-4 w-full max-w-[760px] text-left">
      <button type="button" className={IF_BTN} aria-expanded={phase !== "closed"}
              onClick={() => setPhase(phase === "closed" ? "locked" : "closed")}>
        System diagnostics
      </button>
      {phase !== "closed" && (
        <div className="mt-3 rounded border border-[var(--if-line)] p-3">
          {phase === "locked" ? <PasswordForm onUnlocked={() => setPhase("unlocked")} /> : <Diagnostics />}
        </div>
      )}
    </div>
  );
}
