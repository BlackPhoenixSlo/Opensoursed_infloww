"use client";

import { useCallback, useLayoutEffect, useMemo, useRef, type CSSProperties, type ReactNode } from "react";

import { scenePics, type Cue, type SceneKind, type Scenes } from "./popupOverlay";
import type { SlideLeak } from "./removalCompare";
import { Pic, type Ctx } from "./SitePage";
import { favicon } from "./leakGoogle";
import styles from "./videoScenes.module.css";
import {
  BURST_PIECES, CTA_CARD, OVERT, PILL_CARD, SITES_CARD, cardView, ctaCameras, ctaView, rolled, sceneCards, sceneTexts, sitesView,
  type CardView, type CtaView, type Fav, type PrefabId, type SceneTexts, type Vars,
} from "./videoScenes";
import { foundWord, OPEN_REPORT, type Box, type ScanReport } from "./videoStage";

const BOX_W = 640, BOX_H = 720, PG_W = 390;
const css = (v: Vars | object) => v as CSSProperties;

const MARK = {
  google: { vb: "0 0 256 262", d: [
    ["#4285f4", "M255.878 133.451c0-10.734-.871-18.567-2.756-26.69H130.55v48.448h71.947c-1.45 12.04-9.283 30.172-26.69 42.356l-.244 1.622l38.755 30.023l2.685.268c24.659-22.774 38.875-56.282 38.875-96.027"],
    ["#34a853", "M130.55 261.1c35.248 0 64.839-11.605 86.453-31.622l-41.196-31.913c-11.024 7.688-25.82 13.055-45.257 13.055c-34.523 0-63.824-22.773-74.269-54.25l-1.531.13l-40.298 31.187l-.527 1.465C35.393 231.798 79.49 261.1 130.55 261.1"],
    ["#fbbc05", "M56.281 156.37c-2.756-8.123-4.351-16.827-4.351-25.82c0-8.994 1.595-17.697 4.206-25.82l-.073-1.73L15.26 71.312l-1.335.635C5.077 89.644 0 109.517 0 130.55s5.077 40.905 13.925 58.602z"],
    ["#eb4335", "M130.55 50.479c24.514 0 41.05 10.589 50.479 19.438l36.844-35.974C195.245 12.91 165.798 0 130.55 0C79.49 0 35.393 29.301 13.925 71.947l42.211 32.783c10.59-31.477 39.891-54.251 74.414-54.251"],
  ] },
  x: { vb: "0 0 24 24", d: [["", "M14.234 10.162 22.977 0h-2.072l-7.591 8.824L7.251 0H.258l9.168 13.343L.258 24H2.33l8.016-9.318L16.749 24h6.993zm-2.837 3.299-.929-1.329L3.076 1.56h3.182l5.965 8.532.929 1.329 7.754 11.09h-3.182z"]] },
  mega: { vb: "0 0 24 24", d: [["", "M12 0C5.372 0 0 5.372 0 12s5.372 12 12 12 12-5.372 12-12S18.628 0 12 0zm6.23 16.244a.371.371 0 0 1-.373.372H16.29a.371.371 0 0 1-.372-.372v-4.828c0-.04-.046-.06-.08-.033l-3.32 3.32a.742.742 0 0 1-1.043 0l-3.32-3.32c-.027-.027-.08-.007-.08.033v4.828a.371.371 0 0 1-.372.372H6.136a.371.371 0 0 1-.372-.372V7.757c0-.206.166-.372.372-.372h1.076a.75.75 0 0 1 .525.22l4.13 4.13a.18.18 0 0 0 .26 0l4.13-4.13c.14-.14.325-.22.525-.22h1.075c.206 0 .372.166.372.372z"]] },
  reddit: { vb: "0 0 24 24", d: [["", "M12 0C5.373 0 0 5.373 0 12c0 3.314 1.343 6.314 3.515 8.485l-2.286 2.286C.775 23.225 1.097 24 1.738 24H12c6.627 0 12-5.373 12-12S18.627 0 12 0Zm4.388 3.199c1.104 0 1.999.895 1.999 1.999 0 1.105-.895 2-1.999 2-.946 0-1.739-.657-1.947-1.539v.002c-1.147.162-2.032 1.15-2.032 2.341v.007c1.776.067 3.4.567 4.686 1.363.473-.363 1.064-.58 1.707-.58 1.547 0 2.802 1.254 2.802 2.802 0 1.117-.655 2.081-1.601 2.531-.088 3.256-3.637 5.876-7.997 5.876-4.361 0-7.905-2.617-7.998-5.87-.954-.447-1.614-1.415-1.614-2.538 0-1.548 1.255-2.802 2.803-2.802.645 0 1.239.218 1.712.585 1.275-.79 2.881-1.291 4.64-1.365v-.01c0-1.663 1.263-3.034 2.88-3.207.188-.911.993-1.595 1.959-1.595Zm-8.085 8.376c-.784 0-1.459.78-1.506 1.797-.047 1.016.64 1.429 1.426 1.429.786 0 1.371-.369 1.418-1.385.047-1.017-.553-1.841-1.338-1.841Zm7.406 0c-.786 0-1.385.824-1.338 1.841.047 1.017.634 1.385 1.418 1.385.785 0 1.473-.413 1.426-1.429-.046-1.017-.721-1.797-1.506-1.797Zm-3.703 4.013c-.974 0-1.907.048-2.77.135-.147.015-.241.168-.183.305.483 1.154 1.622 1.964 2.953 1.964 1.33 0 2.47-.81 2.953-1.964.057-.137-.037-.29-.184-.305-.863-.087-1.795-.135-2.769-.135Z"]] },
  instagram: { vb: "0 0 24 24", d: [["", "M7.0301.084c-1.2768.0602-2.1487.264-2.911.5634-.7888.3075-1.4575.72-2.1228 1.3877-.6652.6677-1.075 1.3368-1.3802 2.127-.2954.7638-.4956 1.6365-.552 2.914-.0564 1.2775-.0689 1.6882-.0626 4.947.0062 3.2586.0206 3.6671.0825 4.9473.061 1.2765.264 2.1482.5635 2.9107.308.7889.72 1.4573 1.388 2.1228.6679.6655 1.3365 1.0743 2.1285 1.38.7632.295 1.6361.4961 2.9134.552 1.2773.056 1.6884.069 4.9462.0627 3.2578-.0062 3.668-.0207 4.9478-.0814 1.28-.0607 2.147-.2652 2.9098-.5633.7889-.3086 1.4578-.72 2.1228-1.3881.665-.6682 1.0745-1.3378 1.3795-2.1284.2957-.7632.4966-1.636.552-2.9124.056-1.2809.0692-1.6898.063-4.948-.0063-3.2583-.021-3.6668-.0817-4.9465-.0607-1.2797-.264-2.1487-.5633-2.9117-.3084-.7889-.72-1.4568-1.3876-2.1228C21.2982 1.33 20.628.9208 19.8378.6165 19.074.321 18.2017.1197 16.9244.0645 15.6471.0093 15.236-.005 11.977.0014 8.718.0076 8.31.0215 7.0301.0839m.1402 21.6932c-1.17-.0509-1.8053-.2453-2.2287-.408-.5606-.216-.96-.4771-1.3819-.895-.422-.4178-.6811-.8186-.9-1.378-.1644-.4234-.3624-1.058-.4171-2.228-.0595-1.2645-.072-1.6442-.079-4.848-.007-3.2037.0053-3.583.0607-4.848.05-1.169.2456-1.805.408-2.2282.216-.5613.4762-.96.895-1.3816.4188-.4217.8184-.6814 1.3783-.9003.423-.1651 1.0575-.3614 2.227-.4171 1.2655-.06 1.6447-.072 4.848-.079 3.2033-.007 3.5835.005 4.8495.0608 1.169.0508 1.8053.2445 2.228.408.5608.216.96.4754 1.3816.895.4217.4194.6816.8176.9005 1.3787.1653.4217.3617 1.056.4169 2.2263.0602 1.2655.0739 1.645.0796 4.848.0058 3.203-.0055 3.5834-.061 4.848-.051 1.17-.245 1.8055-.408 2.2294-.216.5604-.4763.96-.8954 1.3814-.419.4215-.8181.6811-1.3783.9-.4224.1649-1.0577.3617-2.2262.4174-1.2656.0595-1.6448.072-4.8493.079-3.2045.007-3.5825-.006-4.848-.0608M16.953 5.5864A1.44 1.44 0 1 0 18.39 4.144a1.44 1.44 0 0 0-1.437 1.4424M5.8385 12.012c.0067 3.4032 2.7706 6.1557 6.173 6.1493 3.4026-.0065 6.157-2.7701 6.1506-6.1733-.0065-3.4032-2.771-6.1565-6.174-6.1498-3.403.0067-6.156 2.771-6.1496 6.1738M8 12.0077a4 4 0 1 1 4.008 3.9921A3.9996 3.9996 0 0 1 8 12.0077"]] },
  tiktok: { vb: "0 0 24 24", d: [["", "M12.525.02c1.31-.02 2.61-.01 3.91-.02.08 1.53.63 3.09 1.75 4.17 1.12 1.11 2.7 1.62 4.24 1.79v4.03c-1.44-.05-2.89-.35-4.2-.97-.57-.26-1.1-.59-1.62-.93-.01 2.92.01 5.84-.02 8.75-.08 1.4-.54 2.79-1.35 3.94-1.31 1.92-3.58 3.17-5.91 3.21-1.43.08-2.86-.31-4.08-1.03-2.02-1.19-3.44-3.37-3.65-5.71-.02-.5-.03-1-.01-1.49.18-1.9 1.12-3.72 2.58-4.96 1.66-1.44 3.98-2.13 6.15-1.72.02 1.48-.04 2.96-.04 4.44-.99-.32-2.15-.23-3.02.37-.63.41-1.11 1.04-1.36 1.75-.21.51-.15 1.07-.14 1.61.24 1.64 1.82 3.02 3.5 2.87 1.12-.01 2.19-.66 2.77-1.61.19-.33.4-.67.41-1.06.1-1.79.06-3.57.07-5.36.01-4.03-.01-8.05.02-12.07z"]] },
} satisfies Record<string, { vb: string; d: string[][] }>;

const ICON = {
  search: <><path d="m21 21-4.34-4.34" /><circle cx="11" cy="11" r="8" /></>,
  scan: <><path d="M3 7V5a2 2 0 0 1 2-2h2" /><path d="M17 3h2a2 2 0 0 1 2 2v2" /><path d="M21 17v2a2 2 0 0 1-2 2h-2" /><path d="M7 21H5a2 2 0 0 1-2-2v-2" /><circle cx="12" cy="12" r="3" /><path d="m16 16-1.9-1.9" /></>,
  check: <path d="M20 6 9 17l-5-5" />,
};

function Mark({ k }: { k: keyof typeof MARK }) {
  const m = MARK[k];
  return <svg className="mark" viewBox={m.vb} aria-hidden="true">{m.d.map(([fill, d], i) => <path key={i} d={d} fill={fill || undefined} />)}</svg>;
}

const Icon = ({ k }: { k: keyof typeof ICON }) => <svg className="icon" viewBox="0 0 24 24" aria-hidden="true">{ICON[k]}</svg>;

const Handle = () => <span className="rm-handle"><span className="rm-knob" /></span>;

function Tail({ live, gone }: { live: ReactNode; gone: string }) {
  return (
    <>
      <span className="vo-stamp"><Icon k="check" />Removed</span>
      <span className="vo-kw"><span className="vo-kw-live">{live}</span><span className="vo-kw-gone">{gone}</span></span>
      <span className="vo-burst">{BURST_PIECES.map((s, i) => <i key={i} style={css(s)} />)}</span>
    </>
  );
}

function Cap({ ico, label, live, gone }: { ico: ReactNode; label: string; live: ReactNode; gone: ReactNode }) {
  return (
    <p className="vo-cap">{ico}<b>{label}</b>
      <span className="vo-st"><span className="vo-st-live">{live}</span><span className="vo-st-gone">{gone}</span></span>
    </p>
  );
}

const GIco = () => <span className="vo-ico vo-ico-g"><Mark k="google" /></span>;

type Pics = (kind: SceneKind, n: number, skip?: number) => SlideLeak[];

function Shot({ pic, ctx, className }: { pic: SlideLeak | undefined; ctx: Ctx; className: string }) {
  return <span className={className}>{pic && <Pic leak={pic} ctx={ctx} className="absolute inset-0 z-[1] h-full w-full bg-transparent" />}</span>;
}

const Letter = ({ f, cls }: { f: Fav; cls: string }) => <span className={cls} style={{ background: f.color }}>{f.letter}</span>;

function Serp({ x, rows, thumbs, ctx, pics }: { x: SceneTexts; rows: Fav[]; thumbs: boolean; ctx: Ctx; pics: Pics }) {
  const p = thumbs ? pics("google", 3) : [];
  return rows.map((f, i) => (
    <div key={i} className="m-result bad"><Letter f={f} cls="fav fav-l" />
      <div><span className="m-site">{f.site}</span><span className="m-title">{x.name}{OVERT[i]}</span>
        {thumbs && i === 0
          ? <span className="m-thumbs">{[1, 2, 3].map((n) => <Shot key={n} pic={p[n - 1]} ctx={ctx} className={`thumb t${n} relative overflow-hidden`} />)}</span>
          : <span className="m-lines"><i /><i /></span>}
      </div>
    </div>
  ));
}

function Search({ x, gi }: { x: SceneTexts; gi?: boolean }) {
  return (
    <>
      <div className="m-search"><span className="vo-q">{x.name} nude leaks</span><Icon k="search" /></div>
      {gi
        ? <div className="m-tabs vo-tabs"><span className="vo-t-all">All</span><span className="vo-t-img">Images<span className="vo-tap" /></span><span>Videos</span></div>
        : <div className="m-tabs vo-tabs"><span className="on">All</span><span>Images</span><span>Videos</span></div>}
    </>
  );
}

function Google({ x, w, ctx, pics }: Body) {
  const own = `onlyfans.com › ${x.handle}`;
  return (
    <>
      <Cap ico={<GIco />} label="Google" live={<>Leaks for {x.name}</>} gone="A few days later: no leaks" />
      <div className="phone vo-phone"><div className="phone-screen">
        <Search x={x} />
        <p className="vo-count">{rolled("About 4,120 results", 3, w)}</p>
        <div className="rm-stage vo-rs">
          <div className="rm-layer rm-live vo-g"><Serp x={x} rows={x.serp} thumbs ctx={ctx} pics={pics} /></div>
          <div className="rm-layer rm-gone vo-g vo-after">
            <div className="m-result good"><span className="fav own" /><div><span className="m-site">{own}</span><span className="m-title">{x.name} | OnlyFans</span>
              <span className="m-links"><i>Posts</i><i>Media</i><i>About</i></span></div></div>
            <div className="m-result good"><span className="fav ig"><Mark k="instagram" /></span><div><span className="m-site">instagram.com › {x.handle}</span>
              <span className="m-title">{x.name} • Instagram photos and videos</span><span className="m-lines"><i /></span></div></div>
            <div className="m-result good"><span className="fav tt"><Mark k="tiktok" /></span><div><span className="m-site">tiktok.com › @{x.handle}</span>
              <span className="m-title">{x.name} | TikTok</span><span className="m-lines"><i /></span></div></div>
            <div className="m-result good"><span className="fav own" /><div><span className="m-site">{own}</span>
              <span className="m-title">Behind the scenes of my new studio</span><span className="m-lines"><i /></span></div></div>
          </div>
          <Handle />
        </div>
      </div></div>
      <Tail live="GOOGLE" gone="GONE." />
    </>
  );
}

const OWN_CAPS = [0, 0, 1, 0, 0, 1];

function GoogleImages({ x, ctx, pics }: Body) {
  const p = pics("google_images", x.caps.length, 3);
  return (
    <>
      <Cap ico={<GIco />} label="Google Images" live={<>Leaked photos of {x.name}</>} gone="No leaks: only their own photos" />
      <div className="phone vo-phone"><div className="phone-screen">
        <Search x={x} gi />
        <div className="rm-stage vo-rs">
          <div className="rm-layer rm-live vo-g">
            <div className="vo-serp"><Serp x={x} rows={x.serp.slice(0, 2)} thumbs={false} ctx={ctx} pics={pics} /></div>
            <div className="vo-grid">
              {x.caps.map((f, i) => (
                <span key={i} className="vo-gc"><Shot pic={p[i]} ctx={ctx} className={`vo-gt vo-th${i % 5} relative overflow-hidden`} />
                  <span className="gi-cap"><Letter f={p[i] ? { site: p[i].site, ...favicon(p[i].site) } : f} cls="gi-fav" /><span className="gi-cap-t">{p[i]?.site ?? f.site}</span></span></span>
              ))}
            </div>
          </div>
          <div className="rm-layer rm-gone vo-g vo-after">
            <div className="vo-grid">
              {OWN_CAPS.map((ig, i) => (
                <span key={i} className="vo-gc"><span className={`vo-gt vo-own vo-o${i % 3}`} />
                  <span className="gi-cap"><span className={ig ? "gi-fav vo-fav-ig" : "gi-fav fav-own"} /><span className="gi-cap-t">{ig ? "Instagram" : x.site}</span></span></span>
              ))}
            </div>
          </div>
          <Handle />
        </div>
      </div></div>
      <Tail live="IMAGES" gone="CLEAN." />
    </>
  );
}

function XPost({ x, gone, ctx, pics }: { x: SceneTexts; gone?: boolean; ctx: Ctx; pics: Pics }) {
  const p = gone ? [] : pics("x", 2, 9);
  return (
    <div className={`rm-layer ${gone ? "rm-gone" : "rm-live"} xp`}>
      <div className="xp-head"><span className="xp-av">L</span><span className="xp-who"><b>Leak Mirror</b><span>@leak.mirror · 2h</span></span>
        <span className="xp-logo"><Mark k="x" /></span></div>
      <p className="xp-text"><span>{x.xL1}</span><span>{x.xL2}</span></p>
      {gone
        ? <div className="xp-media xp-off">This media has been disabled in response to a report by the copyright owner.</div>
        : <div className="xp-media"><Shot pic={p[0]} ctx={ctx} className="rm-th vo-th1 relative overflow-hidden" /><Shot pic={p[1]} ctx={ctx} className="rm-th vo-th2 relative overflow-hidden" /></div>}
      <p className="xp-acts"><span>48</span><span>310</span><span>1.9K</span><span>84K</span></p>
    </div>
  );
}

function X({ x, ctx, pics }: Body) {
  return (
    <>
      <Cap ico={<span className="vo-ico rm-ico-x"><Mark k="x" /></span>} label="X" live="A leak, posted 2 hours ago" gone="A few hours later: no leaks" />
      <div className="vo-panel"><div className="rm-stage vo-rs"><XPost x={x} ctx={ctx} pics={pics} /><XPost x={x} gone ctx={ctx} pics={pics} /><Handle /></div></div>
      <Tail live="X" gone="NOTHING." />
    </>
  );
}

function Reddit({ x, ctx, pics }: Body) {
  const head = <p className="rd-head"><span className="rd-ic"><Mark k="reddit" /></span><b>{x.sub}</b><span>· 5h</span></p>;
  const acts = <p className="rd-acts"><span>▲ 1.2K ▼</span><span>214 comments</span><span>Share</span></p>;
  return (
    <>
      <Cap ico={<span className="vo-ico rm-ico-rd"><Mark k="reddit" /></span>} label="Reddit" live="A few leaks on Reddit" gone="No leaks on Reddit" />
      <div className="vo-panel"><div className="rm-stage vo-rs">
        <div className="rm-layer rm-live rd">{head}<p className="rd-title">{x.rdTitle}</p><Shot pic={pics("forum", 1, 11)[0]} ctx={ctx} className="rd-media vo-th3 relative block overflow-hidden" />{acts}</div>
        <div className="rm-layer rm-gone rd rd-gone">{head}<p className="rd-title">{x.rdTitle}</p>
          <p className="rd-note">[ Removed by Reddit in response to a copyright notice. ]</p><div className="rd-media rd-off" />{acts}</div>
        <Handle />
      </div></div>
      <Tail live="REDDIT" gone="NOTHING." />
    </>
  );
}

function Mega({ x, w, ctx, pics }: Body) {
  return (
    <>
      <Cap ico={<span className="vo-ico rm-ico-mega"><Mark k="mega" /></span>} label="Mega" live="50+ GB of videos" gone="Gone in a day" />
      <div className="vo-panel"><div className="rm-stage vo-rs">
        <div className="rm-layer rm-live mg">
          <div className="agg">
            <Shot pic={pics("mega", 1, 12)[0]} ctx={ctx} className="agg-th vo-th0 relative overflow-hidden" />
            <span className="agg-b"><span className="agg-pill">Trending</span><span className="agg-name">{x.name}</span>
              <span className="agg-meta">{rolled("52 GB · 318 videos", 0, w)}</span></span>
            <span className="agg-open"><span className="mg-m"><Mark k="mega" /></span>Open link</span>
          </div>
          <div className="mg-win">
            <div className="mg-bar"><span className="mg-logo"><Mark k="mega" /></span><span className="mg-title">{x.megaTitle}</span></div>
            <ul className="mg-list">
              <li><span className="mg-fold" /><span className="mg-n">VIDS</span><span className="mg-c">{rolled("318 files", 0, w)}</span></li>
              <li><span className="mg-fold" /><span className="mg-n">IMAGES</span><span className="mg-c">{rolled("640 files", 0, w)}</span></li>
              <li><span className="mg-txt">TXT</span><span className="mg-n">READ THIS.txt</span><span className="mg-c">1 KB</span></li>
            </ul>
          </div>
        </div>
        <div className="rm-layer rm-gone mg mg-gone">
          <span className="mg-bang">!</span>
          <p className="mg-gh">Folder cannot be accessed</p>
          <p>This could be due to the following reasons:</p>
          <ul><li>The folder was deleted or disabled by the folder owner</li><li>The link is incorrect or has expired</li></ul>
        </div>
        <Handle />
      </div></div>
      <Tail live="MEGA 52 GB" gone="GONE." />
    </>
  );
}

type Body = { x: SceneTexts; w: number; ctx: Ctx; pics: Pics };

const PREFAB: Record<PrefabId, (p: Body) => ReactNode> = {
  google: Google, "google-images": GoogleImages, x: X, reddit: Reddit, mega: Mega,
};

function lay(el: HTMLElement, pg: HTMLElement): Box {
  let x = 0, y = 0;
  const w = el.offsetWidth, h = el.offsetHeight;
  for (let e: HTMLElement | null = el; e && e !== pg; e = e.offsetParent as HTMLElement | null) { x += e.offsetLeft; y += e.offsetTop; }
  return { x, y, w, h };
}

const Header = () => <span className="vo-hd"><i className="vo-burger"><i /></i></span>;
const PILL_WORD: Record<string, string> = { cached: "Cached" };

function Cta({ view, handle, report, reduced }: { view: CtaView; handle: string; report: ScanReport | null; reduced: boolean }) {
  const scr = useRef<HTMLDivElement>(null), fld = useRef<HTMLSpanElement>(null), car = useRef<HTMLSpanElement>(null);
  const btn = useRef<HTMLSpanElement>(null), card = useRef<HTMLSpanElement>(null), chip = useRef<HTMLSpanElement>(null);
  const pg0 = useRef<HTMLDivElement>(null), pg1 = useRef<HTMLDivElement>(null), pg2 = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const p0 = pg0.current, p1 = pg1.current, p2 = pg2.current;
    if (!scr.current || !p0 || !p1 || !p2 || !fld.current || !car.current || !btn.current || !card.current || !chip.current) return;
    const cams = ctaCameras({
      W: scr.current.clientWidth, H: scr.current.clientHeight, pgW: PG_W, pgH: [p0.offsetHeight, p1.offsetHeight, p2.offsetHeight],
      fld: lay(fld.current, p0), car: lay(car.current, p0), btn: lay(btn.current, p0), card: lay(card.current, p1), chip: lay(chip.current, p2),
    }, view.u, reduced);
    [p0, p1, p2].forEach((pg, i) => {
      pg.style.setProperty("--cx", cams[i].x.toFixed(1));
      pg.style.setProperty("--cy", cams[i].y.toFixed(1));
      pg.style.setProperty("--cz", cams[i].z.toFixed(4));
    });
  });
  const at = `@${handle}`;
  const tabs: [string, number][] = [["Links", view.tabs[0]], ["Images", view.tabs[1]], ["Sites", view.tabs[2]]];
  return (
    <div className="vo-steps" style={css(view.vars)}>
      <div ref={scr} className="vo-scr">
        <div className="vo-step vo-sc-hero" style={css(view.so[0])}><div ref={pg0} className="vo-pg"><Header /><span className="vo-hero">
          <span className="vo-eyebrow">Leak removal for OnlyFans, Fansly and Patreon creators</span>
          <span className="vo-h1">Leaked content, taken down by a real person. <em>Me.</em></span>
          <span className="vo-lead">Software finds the links. I open every single one, make sure it&apos;s really yours, and file every takedown myself. Nothing goes out in your name until a human has checked it.</span>
          <span ref={fld} className="vo-fld vo-mi"><span className="vo-pre">onlyfans.com/</span><span className="vo-mi-t">{view.typed}</span><span ref={car} className="vo-mi-c" /></span>
          <span className="vo-fld"><span className="vo-pre">@</span><span className="vo-ph-t">Instagram or X (optional)</span></span>
          <span ref={btn} className="vo-mbtn"><Icon k="scan" />Scan now</span>
          <span className="vo-note">Free. No account. You see every link it finds.</span>
        </span></div></div>
        <div className="vo-step vo-sc-scan" style={css(view.so[1])}><div ref={pg1} className="vo-pg"><Header /><span ref={card} className="vo-card">
          <span className="vo-kick">Free scan · OnlyFans</span><span className="vo-ttl-h vo-at">{at}</span>
          <span className="vo-hr" /><span className="vo-ms">{view.status}</span><span className="vo-mb"><i /></span>
          <span className="vo-sk"><span className="vo-sk-tabs"><b /><b /><b /></span>
            {[0, 1, 2, 3, 4].map((i) => <span key={i} className="vo-sk-row"><i /><b /></span>)}
            <span className="vo-sk-strip"><b /><span><i /><i /><i /><i /></span></span></span>
        </span></div></div>
        <div className="vo-step vo-sc-rep" style={css(view.so[2])}><div ref={pg2} className="vo-pg"><Header /><span className="vo-card">
          <span className="vo-kick">Free scan report · OnlyFans</span><span data-handle className="vo-ttl-h vo-at">{at}</span>
          <span className="vo-head"><span ref={chip} data-found className="vo-chip vo-live vo-mc"><b className="vo-mc-n">{view.found}</b><span className="vo-mc-u">{foundWord(view.found)}</span></span>
            <span className="vo-open">{OPEN_REPORT}</span></span>
          <span className="vo-tabs2">{tabs.map(([label, n], i) => <span key={label} className={i ? undefined : "on"}>{label} <b>{n}</b></span>)}</span>
          <span className="vo-rows">
            {view.rows.map((r, i) => (
              <span key={i} data-row className="vo-row" style={css(r.style)}><i className={`vo-th vo-th${i}`} />
                <span className="vo-rt"><b className="vo-dom">{r.dom}</b><span className="vo-ttl">{r.title}</span></span>
                <span className="vo-chip vo-live">{PILL_WORD[report?.rows[i]?.pill ?? ""] ?? "Live"}</span><i className="vo-go" /></span>
            ))}
          </span>
          <span className="vo-more">+ {view.more} more in the full report</span>
          <span className="vo-strip-h">What Google Images shows for <span className="vo-at">{at}</span></span>
          <span className="vo-reveal">Reveal images</span>
          <span className="vo-strip"><i className="vo-th0" /><i className="vo-th1" /><i className="vo-th2" /><i className="vo-th3" /></span>
        </span></div></div>
      </div>
    </div>
  );
}

function Card({ id, view, className = "", children }: { id: string; view: CardView; className?: string; children: ReactNode }) {
  return <div data-prefab={id} className={`vo-pf ${className}`} style={css(view.style)}>{children}</div>;
}

export function VideoScenes({ ctx, cues, t, stageW, name, handle, scenes, report, reduced }: {
  ctx: Ctx; cues: Cue[]; t: number; stageW: number; name: string; handle: string; scenes: Scenes | null; report: ScanReport | null; reduced: boolean;
}) {
  const texts = useMemo(() => sceneTexts(name, handle, scenes, report), [name, handle, scenes, report]);
  const cards = useMemo(() => sceneCards(cues), [cues]);
  const pics = useCallback<Pics>((kind, n, skip = 0) => scenePics(scenes, kind, n, skip), [scenes]);
  const pill = cardView(PILL_CARD, t), sites = cardView(SITES_CARD, t), cta = cardView(CTA_CARD, t);
  const k = stageW / 2 / BOX_W;
  return (
    <div data-overlay aria-hidden="true" className={`${styles.box} pointer-events-none absolute left-1/2 top-0 z-[3]`}
      style={{ width: BOX_W, height: BOX_H, transform: `scale(${k.toFixed(4)})`, transformOrigin: "0 0" }}>
      {cards.map((c, i) => {
        const v = cardView(c, t), Body = PREFAB[c.id];
        return v && <Card key={i} id={c.id} view={v} className={c.id === "google-images" ? "vo-gi" : ""}><Body x={texts} w={v.w} ctx={ctx} pics={pics} /></Card>;
      })}
      {sites && (() => {
        const s = sitesView(t, texts.wall);
        return (
          <Card id="sites" view={sites} className="vo-sites">
            <p className="vo-sites-h"><b className="vo-sites-n">{s.count}</b><span>sites</span></p>
            <ul className="vo-sites-l">{s.items.map((it, i) => <li key={i} style={css(it.style)}><b>{it.name}</b><span>Removed</span></li>)}</ul>
          </Card>
        );
      })()}
      {pill && (
        <Card id="for" view={pill} className="vo-for"><p className="vo-cap"><GIco /><span className="vo-st">for</span><b>{texts.name}</b></p></Card>
      )}
      {cta && (
        <Card id="cta-steps" view={cta} className="vo-cta">
          <Cta view={ctaView(t, texts.handle, report)} handle={texts.handle} report={report} reduced={reduced} />
        </Card>
      )}
    </div>
  );
}

