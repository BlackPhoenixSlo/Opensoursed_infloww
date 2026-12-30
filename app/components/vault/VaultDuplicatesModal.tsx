"use client";


import { useMemo, useReducer } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";

import {
  hideDuplicates,
  useDuplicates,
  type DupeCluster,
  type DupeMember,
} from "@/hooks/useVaultCache";
import { mirrorThumbSrc, thumbWidth } from "@/lib/mediaUrl";
import { IfButton, IfHelp, IfLabel, IfModal, IfNativeSelect } from "@/components/ui/infloww";
import { Notice } from "@/components/vault/Notice";
import { errText } from "@/lib/errText";

import {
  allOff,
  doneText,
  duplicatesReducer,
  hidePayload,
  initialDupesState,
  selectedIdsOf,
} from "./duplicatesReducer";

const BAND_STYLE: Record<string, string> = {
  identical: "border-ok/50 bg-ok/10 text-ok",
  near: "border-info/50 bg-info/10 text-info",
  similar: "border-warn/50 bg-warn/10 text-warn",
  loose: "border-err/50 bg-err/10 text-err",
};

const THRESHOLDS = [
  { v: 0, label: "0 · pixel-identical only" },
  { v: 2, label: "2 · recommended" },
  { v: 4, label: "4 · looser" },
  { v: 6, label: "6 · review every set" },
];

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  return iso.slice(0, 10);
}

function Tile({
  accountId,
  m,
  isOriginal,
  checked,
  onToggle,
}: {
  accountId: string;
  m: DupeMember;
  isOriginal: boolean;
  checked?: boolean;
  onToggle?: () => void;
}) {
  const band = m.band ?? "identical";
  return (
    <figure className="m-0 w-[126px] shrink-0">
      <button
        type="button"
        disabled={isOriginal}
        aria-pressed={isOriginal ? undefined : !!checked}
        onClick={onToggle}
        className={[
          "relative block w-[126px] h-[126px] rounded-lg overflow-hidden border-2 transition-all",
          isOriginal
            ? "border-ok cursor-default"
            : checked
              ? "border-err opacity-100"
              : "border-border opacity-45 hover:opacity-75",
        ].join(" ")}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={mirrorThumbSrc(accountId, m.media_id, false, thumbWidth(126), "cover")}
          alt={`media ${m.media_id}`}
          loading="lazy"
          decoding="async"
          className="w-full h-full object-cover"
        />
        {!isOriginal && (
          <span
            className={[
              "absolute top-1 right-1 w-5 h-5 rounded-md grid place-items-center text-[11px] font-bold",
              checked ? "bg-err text-white" : "bg-black/60 text-fg-dim",
            ].join(" ")}
          >
            {checked && <Check className="h-3.5 w-3.5" aria-hidden />}
          </span>
        )}
      </button>
      <figcaption className="mt-1 text-[12px] leading-tight text-muted">
        <span className="block text-fg-dim/90">#{m.media_id}</span>
        {fmtDate(m.created_at)}
        {m.send_count > 0 && (
          <span className="block text-warn">sent {m.send_count}×</span>
        )}
        {isOriginal ? (
          <span className="mt-0.5 inline-block px-1.5 py-px rounded-full border border-ok/50 bg-ok/10 text-ok text-[12px] font-semibold">
            ORIGINAL · keep
          </span>
        ) : (
          <span
            className={`mt-0.5 inline-block px-1.5 py-px rounded-full border text-[12px] font-semibold ${
              BAND_STYLE[band] ?? BAND_STYLE.identical
            }`}
          >
            {m.exact ? "exact bytes" : `${band} d${m.dhash_dist}/a${m.ahash_dist}`}
          </span>
        )}
      </figcaption>
    </figure>
  );
}

export default function VaultDuplicatesModal({
  accountId,
  onClose,
}: {
  accountId: string;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [state, dispatch] = useReducer(duplicatesReducer, undefined, initialDupesState);
  const { threshold, deselected, phase } = state;
  const busy = phase.kind === "hiding";
  const done = phase.kind === "done" ? phase : null;
  const error = phase.kind === "error" ? phase.msg : "";

  const scan = useDuplicates(accountId, threshold, true);
  const clusters: DupeCluster[] = useMemo(
    () => scan.data?.clusters ?? [],
    [scan.data],
  );

  const selectedIds = useMemo(
    () => selectedIdsOf(clusters, deselected),
    [clusters, deselected],
  );

  // One-way: OF exposes no unhide; ids are frozen at confirm and the relay re-clusters and refuses originals.
  async function doHide() {
    const payload = hidePayload(state);
    if (!payload) return;
    dispatch({ type: "hideStart" });
    try {
      const res = await hideDuplicates(accountId, payload.ids, {
        threshold: payload.threshold,
        onProgress: (done) => dispatch({ type: "progress", done }),
      });
      dispatch({ type: "hideOk", result: res });
    } catch (e) {
      dispatch({ type: "hideFail", msg: errText(e) });
      // eslint-disable-next-line no-console
      console.error("hide duplicates failed", e);
    } finally {
      qc.invalidateQueries({ queryKey: ["vault-duplicates"] });
      qc.invalidateQueries({ queryKey: ["vault-mirror-items"] });
      qc.invalidateQueries({ queryKey: ["vault-cache-summary"] });
      qc.invalidateQueries({ queryKey: ["vault-of-folders-mirror"] });
    }
  }

  const confirming = phase.kind === "confirming" || phase.kind === "hiding";
  return (
    <IfModal
      title="Duplicate media"
      width={820}
      closable={!busy}
      onClose={onClose}
      footer={
        !confirming ? (
          <>
            <IfButton onClick={onClose}>Done</IfButton>
            <IfButton
              variant="primary"
              className="bg-err hover:bg-err/90"
              disabled={selectedIds.length === 0}
              onClick={() => dispatch({ type: "confirm", ids: selectedIds })}
            >
              Remove {selectedIds.length} {selectedIds.length === 1 ? "copy" : "copies"} from
              OnlyFans…
            </IfButton>
          </>
        ) : (
          <>
            <span className="min-w-0 flex-1 basis-60 text-[12px] text-err">
              Removes {phase.frozenIds.length} from your real vault. Originals are kept
              and sent PPVs keep working — but OnlyFans has no undo.
            </span>
            <IfButton disabled={busy} onClick={() => dispatch({ type: "cancel" })}>
              Cancel
            </IfButton>
            <IfButton variant="primary" className="bg-err hover:bg-err/90" disabled={busy} onClick={doHide}>
              {phase.kind === "hiding"
                ? `Removing ${phase.done}/${phase.frozenIds.length}…`
                : "Yes, remove them"}
            </IfButton>
          </>
        )
      }
    >
      <IfHelp className="mt-0">
        Green is the original (first upload, always kept); ticked red copies are hidden from your OnlyFans vault, not deleted.
      </IfHelp>

      <div className="mt-4 flex flex-wrap items-end gap-3">
        <div>
          <IfLabel htmlFor="dupes-threshold">Match strictness</IfLabel>
          <IfNativeSelect
            id="dupes-threshold"
            value={threshold}
            disabled={busy}
            onChange={(e) => dispatch({ type: "threshold", v: Number(e.target.value) })}
          >
            {THRESHOLDS.map((t) => (
              <option key={t.v} value={t.v}>
                {t.label}
              </option>
            ))}
          </IfNativeSelect>
        </div>
        {scan.isFetching && !scan.data?.backfill?.running && <span className="flex h-8 items-center text-muted">scanning…</span>}
        {scan.data && (
          <>
            <span className="flex h-8 items-center text-muted">
              {scan.data.sets} sets · {scan.data.removable} copies ·{" "}
              {scan.data.scanned} items scanned
            </span>
            {scan.data.backfill?.running ? (
              <span className="flex h-8 items-center text-info">
                fetching thumbs {scan.data.backfill.done}/{scan.data.backfill.total} — sets grow as they land
              </span>
            ) : !!scan.data.missing_thumbs && (
              <span className="flex h-8 items-center text-warn" title="OF would not give a picture for these (deleted or failed); retried on the next open after 10 min">
                {scan.data.missing_thumbs} not scannable
              </span>
            )}
            <span className="flex h-8 items-center font-medium text-fg">
              {selectedIds.length} selected for removal
            </span>
          </>
        )}
      </div>

      {done && (
        <Notice tone={done.result.of_error ? "warn" : "ok"}>
          <span>{doneText(done.result, done.total)}</span>
          {Object.entries(done.result.refused).map(([why, ids]) => (
            <span key={why} className="block text-warn">
              refused ({why}): {ids.length}
            </span>
          ))}
          {!!done.result.not_hidden?.length && (
            <span className="block text-warn">
              {done.result.not_hidden.length} not removed — re-scan and try again.
            </span>
          )}
        </Notice>
      )}

      {error && <Notice tone="err">{error}</Notice>}

      <div className="mt-4 flex flex-col gap-3">
        {scan.isLoading && (
          <p className="text-muted">Hashing thumbnails…</p>
        )}
        {scan.data && clusters.length === 0 && (
          <p className="text-muted">No duplicates at this strictness.</p>
        )}
        {clusters.map((c) => {
          const ids = c.dupes.map((d) => d.media_id);
          return (
            <section
              key={c.original.media_id}
              className="rounded-md border border-border bg-bg-elev-1/40"
            >
              <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-1.5 text-[12px]">
                <b className="text-fg">
                  {c.dupes.length} duplicate{c.dupes.length === 1 ? "" : "s"}
                </b>
                <span
                  className={`rounded-full border px-1.5 py-px text-[12px] font-semibold ${
                    BAND_STYLE[c.band] ?? BAND_STYLE.identical
                  }`}
                >
                  {c.band}
                </span>
                <span className="text-muted">
                  {c.original.kind} · original uploaded{" "}
                  {fmtDate(c.original.created_at)}
                </span>
                {c.sent_dupes > 0 && (
                  <span className="text-warn">
                    {c.sent_dupes} already sent
                  </span>
                )}
                <IfButton variant="link" className="ml-auto h-6 text-[12px]" onClick={() => dispatch({ type: "toggleSet", ids })}>
                  {allOff(ids, deselected) ? "Select set" : "Keep all"}
                </IfButton>
              </div>
              <div className="flex gap-2 overflow-x-auto px-3 py-3">
                <Tile accountId={accountId} m={c.original} isOriginal />
                <div className="my-1 w-px shrink-0 bg-border" />
                {c.dupes.map((d) => (
                  <Tile
                    key={d.media_id}
                    accountId={accountId}
                    m={d}
                    isOriginal={false}
                    checked={!deselected.has(d.media_id)}
                    onToggle={() => dispatch({ type: "toggle", id: d.media_id })}
                  />
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </IfModal>
  );
}
