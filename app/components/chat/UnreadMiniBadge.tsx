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

export function GreyMiniBadge() {
  return <>{" "}<span data-red-circle="grey" className="sr-only">unread count unknown</span></>;
}

export function OweMiniBadge({ count, className }: { count: string | null; className?: string }) {
  if (count === null) {
    return <>{" "}<span data-badge="owe" data-amber-circle="grey" className="sr-only">awaiting reply unknown</span></>;
  }
  return (
    <>
      {" "}
      <span data-badge="owe" className={cn(PILL, "bg-warn text-white", className)}>
        {count}{" "}
        <span className="sr-only">awaiting reply</span>
      </span>
    </>
  );
}
