import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

const PILL = cn(MP.creatorTabs.badge, "inline-flex flex-none items-center justify-center");

export function UnreadMiniBadge({ count, className }: { count: number | string | null; className?: string }) {
  return (
    <>
      {" "}
      <span className={cn(PILL, "bg-err text-white", className)}>
        {count}{count !== null && " "}
        <span className="sr-only">unread</span>
      </span>
    </>
  );
}

export function OweMiniBadge({ count, className }: { count: string; className?: string }) {
  return (
    <>
      {" "}
      <span data-badge="owe" className={cn(PILL, "bg-warn text-neutral-950", className)}>
        {count}{" "}
        <span className="sr-only">awaiting reply</span>
      </span>
    </>
  );
}
