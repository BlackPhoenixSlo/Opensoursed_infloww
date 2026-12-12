import { Skeleton, TableSkeleton } from "@/components/ui/Skeleton";
import { useLazyModuleState } from "@/lib/lazyModule";
import { navDataMod } from "@/lib/navDataLazy";
import { hasCreatorColumn, rendersAlone } from "@/lib/popoutRoute";
import { useNativeShellConfirmed } from "@/lib/nativeShell";
import { cn } from "@/lib/utils";

const PERIOD_LABELS = ["Yesterday", "Today", "This week", "This month", "Last 30 days"] as const;
const CARD_PAIRS = [
  ["Subscriptions", "Tips"],
  ["Posts", "Referrals"],
  ["Messages", "Chargebacks"],
] as const;
const ON_CHROME = "bg-nav-surface";

export default function BootSkeleton({ pathname }: { pathname: string }) {
  const native = useNativeShellConfirmed();
  if (rendersAlone(pathname, native)) {
    return (
      <Frame route="messages-pro">
        <main className="min-w-0" style={{ ["--shell-top" as string]: "0px" }}>
          <MessagesProBoot />
        </main>
      </Frame>
    );
  }
  const rail = hasCreatorColumn(pathname) || pathname === "/settings" || pathname.startsWith("/settings/");
  return (
    <Frame route={pathname === "/" ? "dashboard" : "page"}>
      <div className="sticky top-0 z-30 bg-chrome pt-[env(safe-area-inset-top)]">
        <div className="h-[52px] flex items-center gap-2 sm:gap-4 px-3 in-data-[shell=mac]:pl-[84px]">
          <Skeleton className={cn("size-5", ON_CHROME)} />
          <Skeleton className={cn("hidden sm:block h-5 w-24", ON_CHROME)} />
          <div className="ml-auto flex items-center gap-1.5 sm:gap-2">
            <Skeleton className={cn("h-7 w-[46px]", ON_CHROME)} />
            <Skeleton className={cn("h-[34px] w-[60px] rounded-[10px]", ON_CHROME)} />
            <Skeleton className={cn("size-[34px] rounded-full", ON_CHROME)} />
          </div>
        </div>
      </div>
      <div className="flex bg-chrome">
        <div className={cn("hidden lg:flex sticky top-[var(--chrome-top)] h-[calc(100dvh-var(--chrome-top))] shrink-0",
          "flex-col gap-2 bg-chrome pt-3 pb-4 px-3", rail ? "w-[60px] items-center" : "w-64")}>
          {Array.from({ length: 11 }, (_, i) => (
            <Skeleton key={i} className={cn("h-9", rail ? "w-9" : "w-full", ON_CHROME)} />
          ))}
        </div>
        <main className="flex-1 min-w-0 min-h-[calc(100dvh-var(--chrome-top))] bg-bg rounded-tl-xl overflow-clip">
          {pathname === "/" ? <DashboardBoot /> : <PageBoot pathname={pathname} />}
        </main>
      </div>
    </Frame>
  );
}

function Frame({ route, children }: { route: string; children: React.ReactNode }) {
  return (
    <div data-boot-skeleton={route} aria-busy="true">
      <span role="status" className="sr-only">Loading</span>
      {children}
    </div>
  );
}

function DashboardBoot() {
  return (
    <div className="min-h-dvh p-4">
      <div className="mb-4 flex flex-wrap items-center justify-end gap-3">
        <div className="flex w-full md:w-auto rounded-[4px] border border-border bg-bg-elev-1 p-1">
          {PERIOD_LABELS.map((text) => (
            <span key={text}
              className="h-6 flex items-center justify-center whitespace-nowrap rounded-[4px] max-md:flex-1 px-1 md:px-5 text-[12px] text-fg-dim">
              {text}
            </span>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
        <section className="md:col-span-12 rounded-[12px] bg-bg-elev-1 px-6 pb-4 pt-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-[16px] font-medium text-fg">Creator earnings overview</h2>
            <Skeleton className="h-10 w-[140px] rounded-[6px]" />
          </div>
          <div className="mt-4 flex flex-col xl:flex-row">
            <div className="xl:flex-1 min-w-0 md:h-[177px] flex flex-col justify-center pl-6 py-4 md:py-0">
              <span className="w-[45px] h-[45px] rounded-full bg-accent" />
              <span className="text-[12px] leading-[15px] font-medium mt-[18px] mb-3 text-[#1890ff]">Total earnings</span>
              <span className="h-[45px] flex items-center"><Skeleton className="h-[34px] w-32" /></span>
            </div>
            <div className="flex flex-col md:flex-row xl:flex-[3] min-w-0">
              {CARD_PAIRS.map(([a, b], i) => (
                <div key={a} className={cn(
                  "flex-1 min-w-0 md:h-[177px] flex flex-col justify-center gap-4 md:gap-[56px] py-4 md:py-0",
                  "border-t xl:border-t-0 md:border-l border-border", i === 0 && "md:border-l-0 xl:border-l")}>
                  {[a, b].map((k) => (
                    <div key={k} className="flex items-center justify-between gap-2 ml-[35.5px] mr-[38.5px]">
                      <div className="flex flex-col">
                        <span className="h-[28px] flex items-center"><Skeleton className="h-[21px] w-16" /></span>
                        <span className="text-[12px] leading-[17px] text-[#808080]">{k}</span>
                      </div>
                      <Skeleton className="size-[45px] rounded-full" />
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        </section>
        <section className="md:col-span-4 xl:col-span-3 md:row-span-2 min-h-[320px] rounded-[12px] bg-bg-elev-1 px-6 pt-5">
          <Skeleton className="h-4 w-24" />
        </section>
        {[0, 1].map((i) => (
          <section key={i} className="md:col-span-8 xl:col-span-9 h-[200px] rounded-[12px] bg-bg-elev-1 px-6 pt-5">
            <Skeleton className="h-4 w-40" />
          </section>
        ))}
      </div>
    </div>
  );
}

function PageBoot({ pathname }: { pathname: string }) {
  const title = useLazyModuleState(navDataMod, true, false).mod?.findNavLabel(pathname);
  return (
    <div className="min-w-0">
      <div className="flex h-12 items-center border-b border-border bg-bg px-6">
        {title ? <h1 className="truncate text-[16px] font-semibold text-fg">{title}</h1> : <Skeleton className="h-4 w-32" />}
      </div>
      <div className="p-4">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Skeleton className="h-8 w-40" />
          <Skeleton className="h-8 w-28" />
          <Skeleton className="ml-auto h-8 w-24" />
        </div>
        <TableSkeleton />
      </div>
    </div>
  );
}

function MessagesProBoot() {
  return (
    <div className="h-chat flex flex-col overflow-hidden">
      <div className="hidden lg:flex h-12 shrink-0 items-center gap-3 border-b border-border px-4">
        <Skeleton className="h-5 w-32" />
        <Skeleton className="ml-auto h-8 w-24" />
      </div>
      <div className="hidden lg:flex h-10 shrink-0 items-center gap-2 border-b border-border px-3">
        <Skeleton className="h-6 w-28" />
        <Skeleton className="h-6 w-28" />
      </div>
      <div className="lg:hidden shrink-0 px-2 py-1.5 border-b border-border">
        <Skeleton className="h-8 w-full rounded-[6px]" />
      </div>
      <div className="flex-1 min-h-0 lg:flex">
        {/* MP.panes.fanList's width inlined: importing the token module would put this file under the Messages Pro magic-number guard. */}
        <div className="lg:w-100 lg:min-w-100 border-r border-border min-h-0 overflow-hidden">
          <div className="flex h-[52px] items-center gap-6 border-b border-border px-3">
            <Skeleton className="h-6 w-32" />
            <Skeleton className="ml-auto size-6" />
            <Skeleton className="size-6" />
            <Skeleton className="size-6" />
          </div>
          <div className="flex flex-col gap-3 px-2.5 pt-4 pb-3">
            <div className="flex gap-7">
              <Skeleton className="h-7 flex-1 rounded-[6px]" />
              <Skeleton className="h-7 flex-1 rounded-[6px]" />
            </div>
            <div className="flex items-center gap-2.5">
              <Skeleton className="size-[34px] rounded-[6px]" />
              <Skeleton className="size-[34px] rounded-[6px]" />
              <Skeleton className="ml-auto size-6 rounded-full" />
            </div>
            <div className="flex gap-2.5 overflow-hidden">
              {["w-10", "w-24", "w-[70px]", "w-[70px]", "w-20"].map((w, i) => (
                <Skeleton key={i} className={cn("h-[35px] shrink-0 rounded-full", w)} />
              ))}
            </div>
          </div>
          <div role="list" aria-label="Loading conversations" aria-busy="true">
            {Array.from({ length: 6 }, (_, i) => (
              <div
                key={i}
                role="listitem"
                className="h-24 gap-2.5 px-4.75 border-b flex items-center border-[color:var(--inf-rule,color-mix(in_oklab,var(--color-border)_40%,transparent))] animate-pulse motion-reduce:animate-none"
              >
                <div className="size-10 rounded-full shrink-0 bg-bg-elev-1" />
                <div className="gap-2.5 flex-1 min-w-0 flex flex-col">
                  <div className="h-2.75 rounded-md w-[52%] bg-bg-elev-1" />
                  <div className="h-2.75 rounded-md w-[78%] bg-bg-elev-1" />
                </div>
              </div>
            ))}
          </div>
        </div>
        <div className="hidden lg:block flex-1 min-w-0" />
      </div>
    </div>
  );
}
