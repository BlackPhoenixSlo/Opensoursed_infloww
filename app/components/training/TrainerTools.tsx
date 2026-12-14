"use client";


import type { Catalog, SessionFilters, Team } from "@/lib/training";
import { useSetSupervisor } from "@/lib/training";
import { cn } from "@/lib/utils";
import s from "./training.module.css";

export function ResultsFilters({ catalog, team, value, onChange }: {
  catalog: Catalog | undefined;
  team: Team | undefined;
  value: SessionFilters;
  onChange: (f: SessionFilters) => void;
}) {
  const set = (patch: Partial<SessionFilters>) => onChange({ ...value, ...patch });
  const trainees = (Array.isArray(team?.people) ? team.people : []).filter((p) => p.role !== "owner" || p.key === team?.me);
  const active = !!(value.trainee || value.scenario || value.fan_type || value.status || value.supervised);
  return (
    <div className={s.filters} role="group" aria-label="Filter practice chats">
      <select aria-label="Trainee" className={s.filterSelect} value={value.trainee ?? ""} onChange={(e) => set({ trainee: e.target.value || undefined })}>
        <option value="">Everyone</option>
        {trainees.map((p) => <option key={p.key} value={p.key}>{p.key === team?.me ? `${p.name} (you)` : p.name}</option>)}
      </select>
      <select aria-label="Scenario" className={s.filterSelect} value={value.scenario ?? ""} onChange={(e) => set({ scenario: e.target.value || undefined })}>
        <option value="">All scenarios</option>
        {(catalog?.scenarios ?? []).map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select>
      <select aria-label="Fan type" className={s.filterSelect} value={value.fan_type ?? ""} onChange={(e) => set({ fan_type: e.target.value || undefined })}>
        <option value="">All fan types</option>
        {(catalog?.fan_types ?? []).map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select>
      <select aria-label="Status" className={s.filterSelect} value={value.status ?? ""}
        onChange={(e) => set({ status: (e.target.value || undefined) as SessionFilters["status"] })}>
        <option value="">Any status</option>
        <option value="active">In progress</option>
        <option value="scored">Scored</option>
      </select>
      <label className={s.filterCheck}>
        <input type="checkbox" checked={!!value.supervised} onChange={(e) => set({ supervised: e.target.checked || undefined })} />
        My trainees
      </label>
      {active && <button type="button" className={s.textBtn} onClick={() => onChange({})}>Clear</button>}
    </div>
  );
}

export function TeamPanel({ team }: { team: Team }) {
  const setSup = useSetSupervisor();
  const people = Array.isArray(team.people) ? team.people : [];
  const supervisors = people.filter((p) => p.role === "owner" || p.role === "trainer");
  const trainees = people.filter((p) => p.role === "trainee" || p.role === "chatter");
  const nameOf = (key: string | null) => people.find((p) => p.key === key)?.name;
  return (
    <section className={cn(s.panel, s.recent)} aria-labelledby="training-team">
      <h2 id="training-team" className={s.panelTitle}>Team</h2>
      <p className={s.stepSub} style={{ marginLeft: 0 }}>Give each trainee a supervisor. “My trainees” in Results shows only yours.</p>
      {trainees.length === 0 ? (
        <p className={s.emptyText}>No trainees yet. Give someone the Trainee role in Settings, Role Settings.</p>
      ) : (
        <ul className={s.teamList} aria-label="Trainees and supervisors">
          {trainees.map((p) => (
            <li key={p.key} className={s.teamRow}>
              <span className={s.teamName}>
                {p.name}
                <span className={s.teamRole}>{p.role === "trainee" ? "Trainee" : "Chatter"}</span>
              </span>
              <select aria-label={`Supervisor for ${p.name}`} className={s.filterSelect} value={p.supervisor_key ?? ""}
                disabled={setSup.isPending}
                onChange={(e) => setSup.mutate({ trainee_key: p.key, supervisor_key: e.target.value || null })}>
                <option value="">No supervisor</option>
                {supervisors.map((sv) => <option key={sv.key} value={sv.key}>{sv.name}{sv.key === team.me ? " (you)" : ""}</option>)}
                {p.supervisor_key && !supervisors.some((sv) => sv.key === p.supervisor_key) && (
                  <option value={p.supervisor_key}>{nameOf(p.supervisor_key) ?? "Former supervisor"}</option>
                )}
              </select>
            </li>
          ))}
        </ul>
      )}
      {setSup.error && <p role="alert" className={s.alertText}>{setSup.error.message}</p>}
    </section>
  );
}
