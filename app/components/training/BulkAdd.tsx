"use client";


import { useQueryClient } from "@tanstack/react-query";
import { useReducer } from "react";

import { IfModal } from "@/components/ui/infloww";
import { addTraineeLogin, REPORT_KEY, TEAM_KEY } from "@/lib/training";
import { cn } from "@/lib/utils";
import { bulkAddReducer, bulkView, goodRows, INITIAL_BULK } from "./bulkAddForm";
import s from "./training.module.css";

export function BulkAdd({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [form, dispatch] = useReducer(bulkAddReducer, INITIAL_BULK);
  const { text, rows, busy, result } = form;
  const good = goodRows(form);
  const view = bulkView(form);
  const { done, added } = view;

  const readFile = async (f: File | undefined) => {
    if (!f) return;
    dispatch({ type: "file", text: await f.text() });
  };
  const add = async () => {
    dispatch({ type: "start" });
    for (const r of good) {
      try {
        await addTraineeLogin(r);
        dispatch({ type: "result", line: r.line, value: "added" });
      } catch (e) {
        dispatch({ type: "result", line: r.line, value: e instanceof Error ? e.message : "not added" });
      }
    }
    dispatch({ type: "finish" });
    void qc.invalidateQueries({ queryKey: TEAM_KEY });
    void qc.invalidateQueries({ queryKey: REPORT_KEY });
  };

  return (
    <IfModal title="Add Trainees" width={640} className={s.sheetBox} onClose={onClose}
      footer={(
        <div className={s.sheetFoot}>
          <button type="button" className={cn(s.btn, s.btnGrey)} onClick={onClose}>{done ? "Close" : "Cancel"}</button>
          {!rows ? (
            <button type="button" className={cn(s.btn, s.btnBlue)} disabled={!view.canCheck} onClick={() => dispatch({ type: "check" })}>Check</button>
          ) : !done && (
            <button type="button" className={cn(s.btn, s.btnBlue)} disabled={!view.canAdd} onClick={() => void add()}>
              {busy ? "Adding…" : `Add ${good.length} ${good.length === 1 ? "Trainee" : "Trainees"}`}
            </button>
          )}
        </div>
      )}>
      <div className={s.sheet}>
        {!rows ? (
          <>
            <p className={s.sheetHint}>One trainee per line: name, username, password. Each gets a login in Employees with the Trainee role, the same as adding them there by hand. You hand the logins over.</p>
            <textarea aria-label="Trainees CSV" className={s.bulkText} rows={7} value={text} onChange={(e) => dispatch({ type: "text", value: e.target.value })}
              placeholder={"name,username,password\nJess,jess.t,welcome1"} />
            <label className={s.filterCheck}>
              Or upload a CSV file
              <input type="file" accept=".csv,text/csv,text/plain" aria-label="Upload CSV" onChange={(e) => void readFile(e.target.files?.[0])} />
            </label>
          </>
        ) : (
          <>
            <p className={s.sheetHint} role="status">
              {done ? `${added} of ${good.length} added.` : `${good.length} ready, ${rows.length - good.length} with a problem (left out).`}
            </p>
            <div className={s.tableWrap}>
              <table className={s.teamTable} aria-label="Trainees to add">
                <thead><tr><th>Line</th><th>Name</th><th>Username</th><th>Check</th></tr></thead>
                <tbody>
                  {rows.map((r) => {
                    const res = result[r.line];
                    return (
                      <tr key={r.line}>
                        <td>{r.line}</td><td>{r.name}</td><td>{r.username}</td>
                        <td className={r.error || (res && res !== "added") ? "text-err" : "text-ok"}>
                          {r.error ?? (res ? (res === "added" ? "Added" : res) : "Ready")}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {!done && <button type="button" className={s.textBtn} onClick={() => dispatch({ type: "edit" })}>Edit the list</button>}
          </>
        )}
      </div>
    </IfModal>
  );
}
