"use client";


import type { ProxyPool } from "@/lib/relay";
import { POOL_LABEL, cellRowKey, slotLabel } from "./proxyApi";
import { PROXY_TABLE, proxyTh } from "./CreatorEgressTable";

export const msText = (ms: number | null | undefined) => ms == null ? "—" : `${Math.round(ms)} ms`;

export default function PoolTable({ pool }: { pool?: ProxyPool }) {
  const rows = pool?.size ? pool.proxies ?? [] : [];
  if (!rows.length) return null;
  return (
    <section className="mx-4 md:mx-10 mb-10">
      <h2 id="proxy-pool-heading" className="text-base font-semibold mb-4">{POOL_LABEL}</h2>
      <div className="overflow-auto">
        <table className="w-full text-sm" aria-labelledby="proxy-pool-heading">
          <thead>
            <tr className={PROXY_TABLE.headRow}>
              <th className={proxyTh()}>Slot</th>
              <th className={proxyTh()}>Health</th>
              <th className={proxyTh()}>Speed</th>
              <th className={proxyTh(true)}>Creators</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={cellRowKey(r.cell, String(r.slot))} className={PROXY_TABLE.row}>
                <td className="p-4">{slotLabel(r)}</td>
                <td className={`p-4 ${r.health.down ? "text-err" : ""}`}>{r.health.down ? "down" : r.health.state}</td>
                <td className="p-4">{msText(r.ttfb_ms)}</td>
                <td className="p-4">{r.creators}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
