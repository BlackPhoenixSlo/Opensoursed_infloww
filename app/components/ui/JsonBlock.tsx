import { CopyButton } from "@/components/ui/CopyButton";
import { cn } from "@/lib/utils";

export const jsonText = (value: unknown): string => JSON.stringify(value, null, 2) ?? "";

export function JsonBlock({ label, value, testId, className }: {
  label: string; value: unknown; testId?: string; className?: string;
}) {
  if (value == null) return null;
  const text = jsonText(value);
  return (
    <details data-testid={testId} className={cn("rounded-md border border-border", className)}>
      <summary className="cursor-pointer px-2 py-1 text-xs text-fg-dim">{label}</summary>
      <div className="relative border-t border-border">
        <CopyButton text={text} title="Copy JSON" className="absolute right-1 top-1" />
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words p-2 pr-14 font-mono text-[11px] leading-snug text-fg">
          {text}
        </pre>
      </div>
    </details>
  );
}
