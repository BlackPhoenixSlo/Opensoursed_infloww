"use client";

import type { ReactNode } from "react";
import { BarChart2, Heart, Home, Menu, MessageCircle, MessageSquare, Repeat2, Search, Share } from "lucide-react";

import { useSfw } from "@/hooks/useBlurMode";
import { cn } from "@/lib/utils";

import { ThumbImage, useThumb } from "./LeakPreviewTiles";
import { tileLabel } from "./leakPreview";
import type { SlideLeak } from "./removalCompare";
import type { SiteMock } from "./siteMock";

export type Ctx = { accountId: string; scopeAccountId: string | null };

const BOX = "relative min-h-0 min-w-0 overflow-hidden bg-[#2a2a2a]";

export function Pic({ leak, ctx, className, showStatus = false }: { leak: SlideLeak; ctx: Ctx; className?: string; showStatus?: boolean }) {
  const [sfwOn] = useSfw();
  const { view, admitted, loaded, fail } = useThumb(leak, !sfwOn);
  return (
    <span data-live-thumb={leak.leakId} className={cn(BOX, "block", className)}>
      {(view.image || showStatus) && <ThumbImage tile={{ ...leak, accountId: ctx.accountId }} view={view} admitted={admitted}
        scopeAccountId={ctx.scopeAccountId} onError={fail} onLoad={loaded} className="bg-[#2a2a2a] text-white/30" />}
      {showStatus && view.image && <span className="absolute inset-x-0 bottom-0 truncate bg-black/60 px-2 py-0.5 text-[10px] text-white/80">{tileLabel(leak)}</span>}
    </span>
  );
}

const Pics = ({ images, ctx, className }: { images: SlideLeak[]; ctx: Ctx; className?: string }) =>
  images.length ? images.map((l) => <Pic key={l.key} leak={l} ctx={ctx} className={className} />)
    : <span data-thumb="placeholder" className={cn(BOX, "block", className)} />;

function FapelloChrome({ brand, children }: { brand: string; children: ReactNode }) {
  return (
    <div className="absolute inset-0 flex flex-col bg-[#222326] text-white">
      <div className="flex h-9 shrink-0 items-center gap-2.5 border-b border-white/10 bg-[#1b1c1e] px-3">
        <Menu className="h-4 w-4 text-white/60" />
        <span className="text-[16px] font-light tracking-tight text-white/75"><span className="font-semibold text-[#e2457e]">{brand[0]}</span>{brand.slice(1)}</span>
        <span className="ml-auto flex h-6 w-[45%] items-center justify-between rounded-[4px] bg-[#2c2d31] px-2 text-[11px] text-white/50">
          Search<Search className="h-3 w-3" />
        </span>
      </div>
      {children}
    </div>
  );
}

const FP_TAG = "rounded-[3px] px-1.5 text-[10px] font-medium leading-[16px]";
const FP_BTN = "rounded-[4px] px-2.5 py-1 text-[11px] font-semibold";

function FapelloLive({ mock, ctx }: { mock: Extract<SiteMock, { site: "fapello" }>; ctx: Ctx }) {
  const [avatar, ...grid] = mock.images;
  return (
    <FapelloChrome brand={mock.brand}>
      <div className="flex min-h-0 flex-1 flex-col gap-2 p-3">
        <div className="flex min-w-0 items-center gap-3">
          <span className="block h-[68px] w-[68px] shrink-0 rounded-full bg-gradient-to-br from-[#e2457e] to-[#f0883e] p-[2px]">
            {avatar ? <Pic leak={avatar} ctx={ctx} className="h-full w-full rounded-full" />
              : <span className={cn(BOX, "block h-full w-full rounded-full")} />}
          </span>
          <div className="flex min-w-0 flex-col gap-1">
            <span className="truncate text-[15px] font-bold">{mock.name}</span>
            <span className="truncate text-[11px] text-white/55">{mock.aka}</span>
            <span className="flex flex-wrap gap-1">
              <span className={cn(FP_TAG, "bg-[#8fb2f7] text-white")}>OnlyFans</span>
              <span className={cn(FP_TAG, "bg-[#c4a3f3] text-white")}>Instagram</span>
              <span className={cn(FP_TAG, "bg-[#8e9bf3] text-white")}>Twitter</span>
            </span>
            <span className="flex items-center gap-1.5">
              <span className={cn(FP_BTN, "bg-[#dd4b8f]")}>Follow</span>
              <span className={cn(FP_BTN, "bg-[#4a7ef0]")}>Discuss</span>
              <Heart className="h-4 w-4 text-white/80" />
            </span>
          </div>
        </div>
        <div className="flex gap-6 text-[12px] text-white/55">
          <span><span className="tabular-nums">{mock.media}</span> <b className="font-semibold">Media</b></span>
          <span><span className="tabular-nums">{mock.likes}</span> <b className="font-semibold">Like{mock.likes === 1 ? "" : "s"}</b></span>
        </div>
        <div className="flex items-center gap-2"><span className="h-px flex-1 bg-white/15" /><span className="h-2.5 w-2.5 rounded-full border border-white/50" /><span className="h-px flex-1 bg-white/15" /></div>
        {grid.length > 0 && (
          <div className="grid min-h-0 flex-1 grid-cols-4 gap-1">
            {grid.map((l) => <Pic key={l.key} leak={l} ctx={ctx} className="h-full rounded-[3px]" />)}
          </div>
        )}
      </div>
    </FapelloChrome>
  );
}

function FapelloGone({ brand }: { brand: string }) {
  return (
    <FapelloChrome brand={brand}>
      <div className="m-3 flex min-h-0 flex-1 flex-col items-center justify-center gap-1.5 rounded-[6px] bg-[#151515] px-4 text-center">
        <Search className="h-6 w-6 text-white/45" />
        <span className="text-[34px] font-black leading-none text-[#e0465f]">404</span>
        <span className="text-[14px] font-bold">Page Not Found</span>
        <span className="text-[11px] leading-snug text-white/60">The page you are looking for does not exist or has been removed. Try searching or use the links below.</span>
        <span className="mt-1 flex gap-2">
          <span className={cn(FP_BTN, "flex items-center gap-1 bg-[#e0466f]")}><Search className="h-3 w-3" />Search</span>
          <span className={cn(FP_BTN, "flex items-center gap-1 bg-[#4a7ef0]")}><Home className="h-3 w-3" />Go Home</span>
        </span>
        <span className="mt-1 text-[9px] font-semibold tracking-[0.12em] text-white/50 max-md:hidden">POPULAR PAGES</span>
        <span className="flex flex-wrap justify-center gap-1 max-md:hidden">
          {["Trending", "New Models", "Videos", "Random"].map((p) => (
            <span key={p} className="rounded-full border border-white/15 px-2 py-0.5 text-[10px] text-white/75">{p}</span>
          ))}
        </span>
      </div>
    </FapelloChrome>
  );
}

function XPost({ mock, media }: { mock: Extract<SiteMock, { site: "x" }>; media: ReactNode }) {
  const [re, rt, lk, vw] = mock.acts;
  return (
    <div className="absolute inset-0 flex flex-col bg-black p-3 pb-8 text-white">
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[#6a3fb8] text-[14px] font-bold">{mock.author[0]}</span>
        <span className="min-w-0 leading-tight">
          <span className="block truncate text-[14px] font-bold">{mock.author}</span>
          <span className="block truncate text-[12px] text-white/50">{mock.at} · 2h</span>
        </span>
        <span className="ml-auto text-[18px] font-bold">𝕏</span>
      </div>
      <p className="mt-2 text-[13px] leading-snug">{mock.lines[0]}<br />{mock.lines[1]}</p>
      <div className="mt-2 flex min-h-0 flex-1 overflow-hidden rounded-[14px] border border-white/15">{media}</div>
      <div className="mt-2 flex justify-between pr-6 text-[11px] text-white/50">
        <span className="flex items-center gap-1"><MessageCircle className="h-3.5 w-3.5" />{re}</span>
        <span className="flex items-center gap-1"><Repeat2 className="h-3.5 w-3.5" />{rt}</span>
        <span className="flex items-center gap-1"><Heart className="h-3.5 w-3.5" />{lk}</span>
        <span className="flex items-center gap-1"><BarChart2 className="h-3.5 w-3.5" />{vw}</span>
      </div>
    </div>
  );
}

function RedditPost({ mock, media }: { mock: Extract<SiteMock, { site: "reddit" }>; media: ReactNode }) {
  return (
    <div className="absolute inset-0 flex flex-col bg-[#0e1113] p-3 pb-8 text-white">
      <div className="flex min-w-0 items-center gap-1.5 text-[12px]">
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-[#ff4500] text-[10px] font-bold">r/</span>
        <b className="truncate font-semibold">{mock.sub}</b>
        <span className="shrink-0 text-white/50">· 5h</span>
      </div>
      <p className="mt-1.5 text-[14px] font-semibold leading-snug">{mock.title}</p>
      <div className="mt-2 flex min-h-0 flex-1 overflow-hidden rounded-[12px] bg-black">{media}</div>
      <div className="mt-2 flex items-center gap-2 text-[11px] font-semibold text-white/80">
        <span className="rounded-full bg-white/10 px-2.5 py-1">▲ {mock.votes} ▼</span>
        <span className="flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-1"><MessageSquare className="h-3.5 w-3.5" />{mock.comments}</span>
        <span className="flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-1"><Share className="h-3.5 w-3.5" />Share</span>
      </div>
    </div>
  );
}

const Off = ({ text, className }: { text: string; className?: string }) => (
  <span className={cn("flex flex-1 items-center justify-center px-6 text-center text-[12px] leading-snug text-white/60", className)}>{text}</span>
);

export const X_GONE = "This media has been disabled in response to a report by the copyright owner.";
export const REDDIT_GONE = "[ Removed by Reddit in response to a copyright notice. ]";

export function MockLive({ mock, ctx }: { mock: SiteMock; ctx: Ctx }) {
  if (mock.site === "fapello") return <FapelloLive mock={mock} ctx={ctx} />;
  if (mock.site === "x") {
    return <XPost mock={mock} media={<span className="grid flex-1 gap-0.5" style={{ gridTemplateColumns: `repeat(${Math.max(mock.images.length, 1)}, minmax(0, 1fr))` }}>
      <Pics images={mock.images} ctx={ctx} className="h-full" /></span>} />;
  }
  return <RedditPost mock={mock} media={<Pics images={mock.images} ctx={ctx} className="h-full flex-1" />} />;
}

export function MockGone({ mock }: { mock: SiteMock }) {
  if (mock.site === "fapello") return <FapelloGone brand={mock.brand} />;
  if (mock.site === "x") return <XPost mock={mock} media={<Off text={X_GONE} className="bg-[#16181c]" />} />;
  return <RedditPost mock={mock} media={<Off text={REDDIT_GONE} className="bg-[#1a1d1f]" />} />;
}
