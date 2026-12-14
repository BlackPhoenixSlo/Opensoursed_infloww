"use client";


import { usePathname } from "next/navigation";
import { useReducer } from "react";

import { RelayError } from "@/lib/relay";
import { hirePaths, TrainingPathsContext, useHireInfo, useHireStart, useTrainingSession } from "@/lib/training";
import { cn } from "@/lib/utils";
import { buildPayload, hireFormReducer, INITIAL_HIRE_FORM } from "./hireTestForm";
import TrainingChat from "./TrainingChat.tsx";   // the extension: "./TrainingChat" finds trainingChat.ts on a case-insensitive disk
import s from "./training.module.css";

export function hireKey(pathname: string | null): string {
  return decodeURIComponent((pathname ?? "").split("/")[2] ?? "");
}

function Card({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <main className={cn(s.root, "min-h-dvh grid place-items-center p-4")}>
      <section className={cn(s.panel, "w-full max-w-[520px]")} aria-labelledby="hire-title">
        <h1 id="hire-title" className={s.panelTitle}>{title}</h1>
        {children}
      </section>
    </main>
  );
}

function Test({ sessionId }: { sessionId: string }) {
  const q = useTrainingSession(sessionId);
  if (q.data?.done) {
    return (
      <Card title="Thanks, your test is in">
        <p className={s.stepSub} style={{ marginLeft: 0 }}>The agency has your chat and will get back to you. You can close this page.</p>
      </Card>
    );
  }
  return (
    <div className="h-dvh flex flex-col">
      <TrainingChat sessionId={sessionId} applicant />
    </div>
  );
}

export default function HireTest() {
  const key = hireKey(usePathname());
  const info = useHireInfo(key);
  const start = useHireStart(key);
  const [form, dispatch] = useReducer(hireFormReducer, INITIAL_HIRE_FORM);
  const payload = buildPayload(form);
  const sid = start.data?.session.id ?? info.data?.applicant?.session_id ?? null;

  if (sid != null) {
    return (
      <TrainingPathsContext.Provider value={hirePaths(key)}>
        <Test sessionId={String(sid)} />
      </TrainingPathsContext.Provider>
    );
  }
  if (info.isLoading) {
    return <Card title="Hiring test"><p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p></Card>;
  }
  if (info.isError || !info.data) {
    const missing = info.error instanceof RelayError && info.error.status === 404;
    return (
      <Card title={missing ? "This link doesn’t work" : "Something went wrong"}>
        <p className={s.stepSub} style={{ marginLeft: 0 }}>
          {missing ? "Check you copied the whole link, or ask the agency for a new one." : info.error?.message}
        </p>
      </Card>
    );
  }
  const d = info.data;
  if (!d.open) {
    return <Card title="This test is closed"><p className={s.stepSub} style={{ marginLeft: 0 }}>{d.reason} Ask the agency for a new link.</p></Card>;
  }
  return (
    <Card title={d.label ? `Hiring test: ${d.label}` : "Hiring test"}>
      <p className={s.stepSub} style={{ marginLeft: 0 }}>
        You write as the creator, chatting with one fan for {d.minutes} minutes. Build a connection and sell him sets
        from the vault, as you would on a real shift. You get one try, and it starts as soon as you press Start.
      </p>
      <form className="mt-4 flex flex-col gap-3" onSubmit={(e) => {
        e.preventDefault();
        if (payload) start.mutate(payload);
      }}>
        <label className={s.editorField}>
          <span className={s.editorLabel}>Your name</span>
          <input aria-label="Your name" className={s.filterSelect} value={form.name} maxLength={64} required onChange={(e) => dispatch({ type: "edit", field: "name", value: e.target.value })} />
        </label>
        <label className={s.editorField}>
          <span className={s.editorLabel}>Email, Telegram or phone (optional)</span>
          <input aria-label="How to reach you" className={s.filterSelect} value={form.contact} maxLength={120} onChange={(e) => dispatch({ type: "edit", field: "contact", value: e.target.value })} />
        </label>
        {start.error && <p role="alert" className={s.alertText}>{start.error.message}</p>}
        <button type="submit" className={cn(s.btn, s.btnBlue)} disabled={!payload || start.isPending}>
          {start.isPending ? "Starting…" : `Start the ${d.minutes}-minute test`}
        </button>
      </form>
    </Card>
  );
}
