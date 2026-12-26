"use client";

import { useState } from "react";

import { IfButton, IfModal } from "@/components/ui/infloww";
import type { UnsendScope } from "./UnsendChoice";

export function UnsendChoiceDialog({
  dayLimit, site, onChoose, onCancel,
}: {
  dayLimit: boolean;
  site: string;
  onChoose: (scope: UnsendScope) => void;
  onCancel: () => void;
}) {
  const [scope, setScope] = useState<UnsendScope>("chat");

  const option = (value: UnsendScope, label: string) => (
    <label className="flex cursor-pointer items-center gap-2">
      <input type="radio" name="unsend-scope" checked={scope === value} onChange={() => setScope(value)}
        className="h-4 w-4 accent-accent" />
      <span>{label}</span>
    </label>
  );

  return (
    <IfModal title="Unsend message" onClose={onCancel}
      footer={
        <>
          <IfButton onClick={onCancel}>Cancel</IfButton>
          <IfButton variant="primary" className="bg-err hover:bg-err/90" onClick={() => onChoose(scope)}>Unsend</IfButton>
        </>
      }>
      <p className="text-fg-dim">This message was part of a mass send.{dayLimit && ` ${site} allows unsending within ~24h.`}</p>
      <div className="mt-4 flex flex-col gap-3">
        {option("chat", "Unsend from this conversation")}
        {option("all", "Unsend for all recipients")}
      </div>
    </IfModal>
  );
}
