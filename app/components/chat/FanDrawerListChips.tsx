import { useReducer } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";

import type { OFListState } from "@/hooks/useOFUser";
import type { FanId } from "@/lib/fanId";
import { MP } from "@/lib/messagesPro";
import { chatToolWrites } from "@/lib/ofMirrorChatTools";
import { message as writeError } from "@/lib/ofMirrorWrites";
import { cn } from "@/lib/utils";
import { applyListMembership, INITIAL_LIST_DROP, listDropFor, listDropReducer, rowLocked } from "./saveToLists";

export function FanListChips({ accountId, fanId, lists }: { accountId: string; fanId: FanId; lists: OFListState[] }) {
  const qc = useQueryClient();
  const fanKey = `${accountId}:${fanId}`;
  const [state, dispatch] = useReducer(listDropReducer, INITIAL_LIST_DROP);
  const drop = listDropFor(state, fanKey);
  const dropList = (id: string, listName: string) => {
    if (drop.pending[id]) return;
    dispatch({ type: "start", fanKey, id });
    chatToolWrites(accountId, String(fanId), qc).list(id, false).then(
      () => {
        dispatch({ type: "done", fanKey, id });
        applyListMembership(qc, accountId, fanId, id, listName, false);
      },
      (e) => dispatch({ type: "failed", fanKey, id, name: listName, message: writeError(e) }),
    );
  };
  return (
    <>
      <ul className="flex flex-wrap gap-1">
        {lists.map((l) => {
          const id = String(l.id);
          const locked = rowLocked(l);
          const pending = !!drop.pending[id];
          return (
            <li
              key={l.id}
              aria-busy={pending || undefined}
              className={cn(MP.ours.FanDrawer.listChip, "bg-bg-elev-1 border-border", !locked && "group relative inline-flex items-center", pending && "opacity-50")}
            >
              {l.name}
              {!locked && (
                <button
                  type="button"
                  disabled={pending}
                  aria-label={`Remove from ${l.name}`}
                  title={`Remove from ${l.name}`}
                  onClick={() => dropList(id, l.name!)}
                  className={cn(
                    "grid h-3.5 w-3.5 place-items-center rounded-full bg-bg-elev-1 text-fg-dim hover:text-err focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent",
                    "absolute right-0.5 top-1/2 -translate-y-1/2",
                    "opacity-0 pointer-events-none transition-opacity",
                    "group-hover:opacity-100 group-hover:pointer-events-auto group-focus-within:opacity-100 group-focus-within:pointer-events-auto",
                    "[@media(hover:none)]:static [@media(hover:none)]:translate-y-0 [@media(hover:none)]:ml-1 [@media(hover:none)]:opacity-100 [@media(hover:none)]:pointer-events-auto",
                    "disabled:cursor-not-allowed",
                  )}
                >
                  <X className="h-2.5 w-2.5" aria-hidden />
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {drop.error && <p role="alert" className="mt-1 text-xs text-err">{drop.error}</p>}
    </>
  );
}
