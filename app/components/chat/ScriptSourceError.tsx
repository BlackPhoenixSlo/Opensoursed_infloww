import { SCRIPT_SOURCE } from "@/lib/chatSlots";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

export function ScriptSourceError({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <div role="alert" data-testid="script-source-error" className={cn(MP.ours.Composer.notice, "flex items-center text-err")}>
      <span className="flex-1 min-w-0 truncate" title={error}>
        Couldn&apos;t load the {SCRIPT_SOURCE?.label ?? "script"}: {error}
      </span>
      <button type="button" data-testid="script-source-retry" onClick={onRetry}
        className="ml-2 shrink-0 underline hover:text-fg">
        Retry
      </button>
    </div>
  );
}
