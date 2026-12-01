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

export function GreyMiniBadge({ className }: { className?: string }) {
  return (
    <>
      {" "}
      <span data-red-circle="grey" className={cn(PILL, "bg-fg-dim text-white", className)}>
        <span className="sr-only">unread count unknown</span>
      </span>
    </>
  );
}

export function OweMiniBadge({ count, className }: { count: string | null; className?: string }) {
  return (
    <>
      {" "}
      {count === null ? (
        <span data-badge="owe" data-amber-circle="grey" className={cn(PILL, "bg-fg-dim ring-1 ring-inset ring-warn/60", className)}>
          <span className="sr-only">awaiting reply unknown</span>
        </span>
      ) : (
        <span data-badge="owe" className={cn(PILL, "bg-warn/20 text-warn ring-1 ring-inset ring-warn/60", className)}>
          {count}{" "}
          <span className="sr-only">awaiting reply</span>
        </span>
      )}
    </>
  );
}

export function NotifMiniBadge({ count, className }: { count: number; className?: string }) {
  return (
    <>
      {" "}
      <span className={cn(PILL, "bg-[var(--inf-online,var(--color-ok))] text-white", className)}>
        {count > 99 ? "99+" : count}{" "}
        <span className="sr-only">notifications</span>
      </span>
    </>
  );
}
