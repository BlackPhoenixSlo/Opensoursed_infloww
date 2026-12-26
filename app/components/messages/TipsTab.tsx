"use client";


import { useState } from "react";

import CsvExportButton from "@/components/messages/CsvExportButton";
import MessagesFeedList from "@/components/messages/MessagesFeedList";
import MessagesFilters from "@/components/messages/MessagesFilters";
import TipRow from "@/components/messages/TipRow";
import { buildTipsListQuery, useTipsList } from "@/hooks/useTipsList";

interface Props {
  from: string | null;
  to: string | null;
  presetFanQuery?: string | null;
}

export default function TipsTab({ from, to, presetFanQuery }: Props) {
  const [accountId, setAccountId] = useState<string | null>(null);
  const [employeeId, setEmployeeId] = useState<number | null>(null);
  const [fanQuery, setFanQuery] = useState(presetFanQuery ?? "");

  const params = {
    from,
    to,
    account_id: accountId,
    employee_id: employeeId,
    fan_query: fanQuery,
  };
  const q = useTipsList(params);

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <MessagesFilters
          accountId={accountId}
          onAccountChange={setAccountId}
          employeeId={employeeId}
          onEmployeeChange={setEmployeeId}
          status="all"
          onStatusChange={() => {}}
          showStatus={false}
          fanQuery={fanQuery}
          onFanQueryChange={setFanQuery}
        />
        <div className="hidden md:flex items-center gap-2">
          <CsvExportButton
            path="/admin/tips-list"
            query={buildTipsListQuery(params, null, true)}
            disabled={!from || !to}
            title="Download the filtered tips as CSV (up to 50,000 rows)"
          />
        </div>
      </div>

      <MessagesFeedList
        query={q}
        emptyText="No tips in this window."
        renderRow={(r) => <TipRow key={`${r.account_id}:${r.transaction_id}`} row={r} />}
      />
    </div>
  );
}
