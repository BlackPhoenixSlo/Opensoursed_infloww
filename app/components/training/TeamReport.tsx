"use client";


import Link from "next/link";
import { Download } from "lucide-react";
import { useState } from "react";

import { downloadBlob } from "@/lib/saveFile";
import { teamCsv, useSetSupervisor, useTeamReport, type Catalog, type Team } from "@/lib/training";
import { cn } from "@/lib/utils";
import { BulkAdd } from "./BulkAdd";
import { AssignDrill, LiveStart } from "./Drills";
import { timeLabel } from "./thread";
import s from "./training.module.css";

export function TeamReport({ team, catalog, owner }: { team: Team; catalog: Catalog; owner: boolean }) {
  const q = useTeamReport(true);
  const setSup = useSetSupervisor();
  const [sup, setSupFilter] = useState("");
  const [modal, setModal] = useState<null | { kind: "drill" | "live"; trainee: { key: string; name: string } } | { kind: "bulk" }>(null);
  const people = Array.isArray(team.people) ? team.people : [];
  const supervisors = people.filter((p) => p.role === "owner" || p.role === "trainer");
  const all = q.data ?? [];
  const rows = sup === "" ? all : sup === "none" ? all.filter((r) => !r.supervisor_key) : all.filter((r) => r.supervisor_key === sup);
  const download = () => downloadBlob("training-team.csv", new Blob([teamCsv(rows)], { type: "text/csv" }));
  return (
    <section className={cn(s.panel, s.recent)} aria-labelledby="training-team">
      <div className={s.stepHead}>
        <h2 id="training-team" className={s.panelTitle}>Team</h2>
        <span className="flex flex-wrap items-center gap-2">
          <select aria-label="Filter by supervisor" className={s.filterSelect} value={sup} onChange={(e) => setSupFilter(e.target.value)}>
            <option value="">All supervisors</option>
            <option value="none">No supervisor</option>
            {supervisors.map((sv) => <option key={sv.key} value={sv.key}>{sv.name}{sv.key === team.me ? " (you)" : ""}</option>)}
          </select>
          {owner && <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => setModal({ kind: "bulk" })}>Add Trainees</button>}
          <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={download} disabled={!rows.length}>
            <Download aria-hidden />Export CSV
          </button>
        </span>
      </div>
      {q.isError ? <p role="alert" className={s.alertText}>{q.error.message}</p>
        : !q.data ? <p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p>
          : rows.length === 0 ? <p className={s.emptyText}>No trainees here. Give someone the Trainee role in Settings, Role Settings.</p> : (
            <div className={s.tableWrap}>
              <table className={s.teamTable} aria-label="Team results">
                <thead>
                  <tr><th>Name</th><th>Supervisor</th><th>Chats</th><th>Avg (last 5)</th><th>Best</th><th>Live chats</th><th>Repeats most</th><th>Last active</th><th /></tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key}>
                      <td><Link href={`/training?chatter=${encodeURIComponent(r.key)}`} data-tour="team-name" className={s.teamName}>{r.name}</Link></td>
                      <td>
                        <select aria-label={`Supervisor for ${r.name}`} className={s.filterSelect} value={r.supervisor_key ?? ""}
                          disabled={setSup.isPending}
                          onChange={(e) => setSup.mutate({ trainee_key: r.key, supervisor_key: e.target.value || null })}>
                          <option value="">None</option>
                          {supervisors.filter((sv) => sv.key !== r.key).map((sv) => <option key={sv.key} value={sv.key}>{sv.name}</option>)}
                        </select>
                      </td>
                      <td>{r.chats}</td>
                      <td>{r.average_last_five ?? "–"}</td>
                      <td>{r.best ?? "–"}</td>
                      <td><span className={cn(s.readyTag, r.ready_for_live ? s.readyYes : s.readyNo)}>{r.ready_for_live ? "Ready" : "Not yet"}</span></td>
                      <td>{r.top_mistake ?? "–"}</td>
                      <td>{r.last_active ? timeLabel(r.last_active) : "–"}</td>
                      <td>
                        <span className="flex gap-1.5">
                          <button type="button" data-tour="give-practice" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => setModal({ kind: "drill", trainee: { key: r.key, name: r.name } })}>Give Practice</button>
                          {r.key !== team.me && (
                            <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => setModal({ kind: "live", trainee: { key: r.key, name: r.name } })}>Play the Fan</button>
                          )}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      {setSup.error && <p role="alert" className={s.alertText}>{setSup.error.message}</p>}
      {modal?.kind === "drill" && <AssignDrill catalog={catalog} trainee={modal.trainee} onClose={() => setModal(null)} />}
      {modal?.kind === "live" && <LiveStart catalog={catalog} trainee={modal.trainee} onClose={() => setModal(null)} />}
      {modal?.kind === "bulk" && <BulkAdd onClose={() => setModal(null)} />}
    </section>
  );
}
