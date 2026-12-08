"use client";


import { Layers } from "lucide-react";

import { useModelGroups } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { usePickAllModels } from "@/hooks/usePickAllModels";
import { MP } from "@/lib/messagesPro";
import { extraTitle } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";
import { ModelGroupSelect } from "./ModelGroupSelect";

const G = MP.ours.ModelGroupSelect;
const ALL_MODELS_DETAIL = "All models";
export const GROUP_CHAT_DETAIL = "Add to group chat tab";

export function AllModelsTab() {
  const { pickAll } = usePickAllModels();
  const { scope } = useScope();
  const groups = useModelGroups();
  const group = groups?.active ?? null;
  const active = scope.kind === "all";
  const label = group?.name ?? "All Models";
  const tone = active
    ? "bg-accent text-white border-white/30"
    : "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent-hover))] border-accent/30 hover:bg-accent hover:text-white";
  return (
    <div data-testid="mp-all-models" className={cn(G.split, "relative self-end inline-flex")}>
      <button
        type="button"
        onClick={pickAll}
        aria-pressed={active}
        title={extraTitle("All Models", group ? `Group: ${group.name}` : ALL_MODELS_DETAIL)}
        className={cn(MP.windowHeader.allModels, G.pick, groups && G.pickJoined, "inline-flex items-center whitespace-nowrap transition-colors", tone)}
      >
        <Layers aria-hidden className={cn(MP.windowHeader.allModelsIcon, "flex-none")} />
        <span className={cn(G.label, "min-w-0 truncate")}>{label}</span>
      </button>
      <ModelGroupSelect className={tone} />
    </div>
  );
}
