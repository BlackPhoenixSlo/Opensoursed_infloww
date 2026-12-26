"use client";


import { useMemo, useState } from "react";

import CsvExportButton from "@/components/messages/CsvExportButton";
import GroupMassButton from "@/components/messages/GroupMassButton";
import MessagesFeedList from "@/components/messages/MessagesFeedList";
import MessagesFilters from "@/components/messages/MessagesFilters";
import MessageRow from "@/components/messages/MessageRow";
import { buildPaidMessagesQuery, usePaidMessages, type PaidStatus } from "@/hooks/usePaidMessages";

interface Props {
  from: string | null;
  to: string | null;
}

export default function PaidMessagesTab({ from, to }: Props) {
  const [accountId, setAccountId] = useState<string | null>(null);
  const [employeeId, setEmployeeId] = useState<number | null>(null);
  const [status, setStatus] = useState<PaidStatus>("all");
  const [fanQuery, setFanQuery] = useState("");

  const params = useMemo(
    () => ({
      from,
      to,
      account_id: accountId,
      employee_id: employeeId,
      status,
      // explicit so the CSV export matches what the PPV tab shows (also backend defaults)
      type: "paid" as const,
      direction: "out" as const,
      fan_query: fanQuery,
    }),
    [from, to, accountId, employeeId, status, fanQuery],
  );

  const q = usePaidMessages(params);

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <MessagesFilters
          accountId={accountId}
          onAccountChange={setAccountId}
          employeeId={employeeId}
          onEmployeeChange={setEmployeeId}
          status={status}
          onStatusChange={setStatus}
          fanQuery={fanQuery}
          onFanQueryChange={setFanQuery}
        />
        <div className="hidden md:flex items-center gap-2">
          <GroupMassButton accountId={accountId} />
          <CsvExportButton
            path="/admin/paid-messages"
            query={buildPaidMessagesQuery(params, null, { format: "csv" })}
            disabled={!from || !to}
          />
        </div>
      </div>

      <MessagesFeedList
        query={q}
        emptyText="No paid messages in this window."
        renderRow={(r) => <MessageRow key={`${r.account_id}:${r.fan_id}:${r.message_id}`} row={r} />}
      />
    </div>
  );
}
