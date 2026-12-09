import { useId, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { describe, expect, it } from "vitest";

import { useNotWiredNote } from "@/components/chat/NotWired";
import { FANVUE_CONTROLS, refusalText, type ControlRow } from "@/lib/fanvueControls";
import type { FanvueReads, ReadFailure, ReadName } from "@/lib/fanvueReads";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import {
  LACKS_TEXT, PROBLEMS, RUNS, formatFinding, pageSetProblems, staleRows, sweepPage, type Problem, type SweepRoute, type SweepState,
} from "@/test-support/fanvueControlSweep";

import { useRouter } from "next/navigation";

const ACCOUNT_ROWS = ["/settings/account#name", "/settings/account#handle", "/settings/account#avatar"] as const;

function Clean({ drop, swap, children }: { drop?: string; swap?: Record<string, ReactNode>; children?: ReactNode }) {
  return (
    <div>
      {ACCOUNT_ROWS.filter((id) => id !== drop).map((id) => swap?.[id] ?? <ControlButton key={id} id={id}>Edit</ControlButton>)}
      {swap?.["shell#retry"] ?? <button type="button" data-oi-control="shell#retry">Retry</button>}
      <a data-oi-control="shell#manage-creators" href="/creators">Manage creators</a>
      {children}
    </div>
  );
}

function Disclosure({ depth, deep = <button type="button">Deep</button> }: { depth: number; deep?: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" data-oi-control="shell#retry" aria-expanded={open} onClick={() => setOpen(true)}>More {depth}</button>
      {open && createPortal(
        <div role="dialog">{depth < 2 ? <Disclosure depth={depth + 1} deep={deep} /> : deep}</div>,
        document.body,
      )}
    </>
  );
}

const NAME_REASON = "not wired: read-only for now";
const NAME_TEXT = "Read-only for now";

function Greyed({ note = "click", onClick, stale, noEnter }: { note?: "click" | "none"; onClick?: () => void; stale?: boolean; noEnter?: boolean }) {
  const n = useNotWiredNote();
  const desc = useId();
  return (
    <span>
      <button type="button" data-oi-control="/settings/account#name" aria-disabled="true" title={NAME_TEXT} data-oi-reason={NAME_REASON} aria-describedby={desc}
        onKeyDown={(e) => { if (noEnter && e.key === "Enter") e.preventDefault(); }}
        onClick={(e) => { if (note === "click") n.onClick(e); onClick?.(); }}>Edit</button>
      <span id={desc}>{NAME_TEXT}</span>
      {(n.open || stale) && <span role="status">{NAME_TEXT}</span>}
    </span>
  );
}

function SiblingNote() {
  const n = useNotWiredNote();
  return (
    <span>
      <button type="button" data-oi-control="/settings/account#name" aria-disabled="true" title={NAME_TEXT} data-oi-reason={NAME_REASON} aria-describedby="plant-a"
        onClick={n.onClick}>Edit</button>
      <span id="plant-a">{NAME_TEXT}</span>
      {n.open && <span role="status">{NAME_TEXT}</span>}
      <button type="button" data-oi-control="/settings/account#handle" aria-disabled="true" title={NAME_TEXT} data-oi-reason={NAME_REASON} aria-describedby="plant-b"
        onClick={n.onClick}>Handle</button>
      <span id="plant-b">{NAME_TEXT}</span>
    </span>
  );
}

function Reveal({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" data-oi-control="shell#retry" aria-expanded={open} onClick={() => setOpen(true)}>More</button>
      {open && children}
    </>
  );
}

function Loader({ url }: { url: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" data-oi-control="shell#retry" aria-expanded={open} onClick={() => { setOpen(true); fetch(url).catch(() => {}); }}>
      Load
    </button>
  );
}

function GreyedFetch() {
  const c = useManagerControl("/settings/account#name")!;
  const props = c.props as typeof c.props & { onClick: (e: React.MouseEvent) => void };
  return (
    <span>
      <button type="button" {...props} onClick={(e) => { props.onClick(e); fetch("/admin/vault-ai/items").catch(() => {}); }}>Edit</button>
      {c.note}
    </span>
  );
}

function GreyedBack() {
  const router = useRouter();
  return <Greyed onClick={() => router.back()} />;
}

function RefusedUnmarked() {
  return (
    <span>
      <button type="button" data-oi-control="shell#retry" title={refusalText(LACKS_TEXT)} data-oi-reason={LACKS_TEXT} aria-describedby="plant-lacks">Retry</button>
      <span id="plant-lacks">{refusalText(LACKS_TEXT)}</span>
    </span>
  );
}

function WrongTitle() {
  const [open, setOpen] = useState(false);
  return (
    <span key="p">
      <button type="button" data-oi-control="/settings/account#name" aria-disabled="true" title="wrong" data-oi-reason={NAME_REASON} aria-describedby="plant-desc"
        onClick={() => setOpen(true)}>Edit</button>
      <span id="plant-desc">{NAME_TEXT}</span>
      {open && <span role="status">wrong</span>}
    </span>
  );
}

const lacksElsewhere: ReadFailure = { kind: "lacks", reason: "platform_lacks:something_else" };

const swapName = (ui: ReactNode) => ({ "/settings/account#name": <span key="p">{ui}</span> });
const EDIT = 'button "Edit" [/settings/account#name]';

const routeOf = (ui: ReactNode): SweepRoute => ({
  key: "/fanvue-manager/plant", urls: ["/fanvue-manager/plant"], pages: ["/settings/account"], read: true, render: () => <>{ui}</>,
});

const TABS = ["earnings", "subscribers"].map((t) => `/fanvue-manager/insights?tab=${t}`);
const tabRows = (id: string): readonly ControlRow[] => FANVUE_CONTROLS.filter((r) => r.page !== "/insights" || r.id === id);

function tabRoute(view: (tab: number, reads: FanvueReads) => ReactNode): SweepRoute {
  return {
    key: "/fanvue-manager/insights", urls: TABS, pages: ["/settings/account", "/insights"], read: true,
    render: (url, reads) => <Clean>{view(TABS.indexOf(url), reads)}</Clean>,
  };
}

function readThen(reads: FanvueReads, name: ReadName, ui: ReactNode): ReactNode {
  (reads[name] as () => Promise<unknown>)().catch(() => {});
  return ui;
}

type Plant = {
  name: string; problem: Problem; state?: SweepState; targets: string[]; detail?: string;
  ui?: ReactNode; route?: SweepRoute; rows?: readonly ControlRow[];
};

const PLANTS: Plant[] = [
  { name: "unmarked button", problem: "unmarked", targets: ['button "Plant"'], ui: <Clean><button type="button">Plant</button></Clean> },
  {
    name: "two identical-looking unmarked buttons", problem: "unmarked", targets: ['button "Plant"', 'button "Plant" #2'],
    ui: <Clean><button type="button">Plant</button><button type="button">Plant</button></Clean>,
  },
  { name: "unmarked clickable div", problem: "unmarked", targets: ['div "Plant"'], ui: <Clean><div onClick={() => {}}>Plant</div></Clean> },
  {
    name: "unrelated button under a marked wrapper", problem: "unmarked", targets: ['button "Plant"'],
    ui: <Clean><div data-oi-control="shell#manage-creators"><span>Creators</span><button type="button">Plant</button></div></Clean>,
  },
  {
    name: "button in an unmarked dialog inside a marked wrapper", problem: "unmarked", targets: ['button "Plant"'],
    ui: <Clean><div data-oi-control="shell#manage-creators"><div role="dialog"><button type="button">Plant</button></div></div></Clean>,
  },
  { name: "unmarked item in a portalled menu two levels deep", problem: "unmarked", targets: ['button "Deep"'], ui: <Clean><Disclosure depth={1} /></Clean> },
  { name: "id of another page", problem: "unknown-id", targets: ['button "Plant" [/vault#upload]'], ui: <Clean><button type="button" data-oi-control="/vault#upload">Plant</button></Clean> },
  { name: "id with no row", problem: "unknown-id", targets: ['button "Plant" [/settings/account#typo]'], ui: <Clean><button type="button" data-oi-control="/settings/account#typo">Plant</button></Clean> },
  { name: "hidden row rendered", problem: "hidden-rendered", targets: ['a "Feed" [nav#/feed]'], ui: <Clean><a data-oi-control="nav#/feed" href="/fanvue-manager/home">Feed</a></Clean> },
  {
    name: "greyed row without its marks", problem: "greyed-unmarked", targets: [EDIT],
    ui: <Clean swap={swapName(<button type="button" data-oi-control="/settings/account#name">Edit</button>)} />,
  },
  { name: "greyed row whose title is not its reason", problem: "greyed-unmarked", targets: [EDIT], ui: <Clean swap={{ "/settings/account#name": <WrongTitle key="p" /> }} /> },
  { name: "greyed row whose only note is a stale one", problem: "greyed-unmarked", targets: [EDIT], ui: <Clean swap={swapName(<Greyed note="none" stale />)} /> },
  {
    name: "greyed row whose click shows its note but Enter does not", problem: "greyed-unmarked", targets: [EDIT],
    detail: "Enter shows no fresh note with the reason beside it", ui: <Clean swap={swapName(<Greyed noEnter />)} />,
  },
  {
    name: "greyed row whose click opens only its sibling's note", problem: "greyed-unmarked", targets: ['button "Handle" [/settings/account#handle]'],
    ui: <Clean swap={{ "/settings/account#name": <SiblingNote key="p" />, "/settings/account#handle": <span key="h" /> }} />,
  },
  {
    name: "broken second control with the same id", problem: "greyed-unmarked", targets: [`${EDIT} #2`],
    ui: <Clean swap={swapName(<Greyed />)}><Greyed note="none" /></Clean>,
  },
  {
    name: "broken control behind the second of two identical disclosures", problem: "unmarked", targets: ['button "Plant"'],
    ui: <Clean><Reveal><button type="button" data-oi-control="shell#retry">Fine</button></Reveal><Reveal><button type="button">Plant</button></Reveal></Clean>,
  },
  {
    name: "disclosure that never opens", problem: "dead-disclosure", targets: ['button "Menu" [shell#retry]'],
    ui: <Clean><button type="button" data-oi-control="shell#retry" aria-haspopup="menu">Menu</button></Clean>,
  },
  {
    name: "refused wired control with no marks", problem: "greyed-unmarked", state: "lacks", targets: ['button "Top" [/insights#top-spenders]'],
    route: {
      ...routeOf(null), navRows: ["/insights#top-spenders"],
      render: (_, reads) => <Clean>{readThen(reads, "topSpenders", <button type="button" data-oi-control="/insights#top-spenders">Top</button>)}</Clean>,
    },
  },
  {
    name: "tab row on a tab that does not read its data", problem: "unknown-id", targets: ['button "Top" [/insights#top-spenders]'], rows: tabRows("/insights#top-spenders"),
    route: tabRoute((tab, reads) => readThen(reads, tab === 0 ? "topSpenders" : "subscribersChart",
      <button type="button" data-oi-control="/insights#top-spenders">Top</button>)),
  },
  {
    name: "tab row missing on one tab that reads its data", problem: "stale-row", targets: ["/insights#charts"], rows: tabRows("/insights#charts"),
    route: tabRoute((tab, reads) => readThen(reads, "earningsChart",
      tab === 0 && <button type="button" data-oi-control="/insights#charts">Charts</button>)),
  },
  {
    name: "nav row marked on something that is not its link", problem: "stale-row", targets: ["nav#/settings/account"],
    route: { ...routeOf(<Clean><button type="button" data-oi-control="nav#/settings/account">Account</button></Clean>), navRows: ["nav#/settings/account"] },
  },
  { name: "greyed row that goes back on click", problem: "greyed-unmarked", targets: [EDIT], ui: <Clean swap={swapName(<GreyedBack />)} /> },
  {
    name: "greyed row revealed by a disclosure shows no note", problem: "greyed-unmarked", targets: [EDIT],
    ui: <Clean swap={swapName(<Disclosure depth={2} deep={<Greyed note="none" />} />)} />,
  },
  {
    name: "refused wired row without aria-disabled", problem: "greyed-unmarked", state: "lacks", targets: ['button "Retry" [shell#retry]'],
    ui: <Clean swap={{ "shell#retry": <RefusedUnmarked key="p" /> }} />,
  },
  {
    name: "greyed row natively disabled", problem: "greyed-disabled", targets: [EDIT],
    ui: <Clean swap={{ "/settings/account#name": <ControlButton key="p" id="/settings/account#name" disabled>Edit</ControlButton> }} />,
  },
  {
    name: "wired row with greyed marks", problem: "wired-greyed", targets: ['button "Retry" [shell#retry]'],
    ui: <Clean swap={{ "shell#retry": <button key="p" type="button" data-oi-control="shell#retry" aria-disabled="true">Retry</button> }} />,
  },
  {
    name: "wired row greyed with another reason in the lacks state", problem: "lacks-reason-mismatch", state: "lacks", targets: ['button "Retry" [shell#retry]'],
    ui: <Clean swap={{ "shell#retry": <ControlButton key="p" id="shell#retry" refusal={lacksElsewhere}>Retry</ControlButton> }} />,
  },
  { name: "link to no Manager page", problem: "dead-link", targets: ['a "Nope" [shell#manage-creators]'], ui: <Clean><a data-oi-control="shell#manage-creators" href="/fanvue-manager/nope">Nope</a></Clean> },
  { name: "external link", problem: "dead-link", targets: ['a "Out" [shell#manage-creators]'], ui: <Clean><a data-oi-control="shell#manage-creators" href="https://example.test/">Out</a></Clean> },
  {
    name: "fetch on a disclosure click", problem: "fetch", targets: ['button "Load" [shell#retry]'],
    ui: <Clean><Loader url="/api/plant" /></Clean>,
  },
  {
    name: "malformed fetch swallowed by the caller", problem: "fetch", targets: ['button "Load" [shell#retry]'],
    ui: <Clean><Loader url="http://[" /></Clean>,
  },
  { name: "allow-listed AI fetch on a greyed click", problem: "fetch", targets: [EDIT], ui: <Clean swap={swapName(<GreyedFetch />)} /> },
  { name: "row that never renders", problem: "stale-row", targets: ["/settings/account#avatar"], ui: <Clean drop="/settings/account#avatar" /> },
];

async function sweepAll(route: SweepRoute, runs: readonly (readonly [SweepState, "desktop" | "phone"])[], rows?: readonly ControlRow[]) {
  const findings = [];
  const seen = new Set<string>();
  const called = new Map<string, Set<ReadName>>();
  for (const [state, viewport] of runs) {
    const run = await sweepPage(route, { state, viewport, rows });
    findings.push(...run.findings);
    for (const k of run.seen) seen.add(k);
    for (const [u, names] of run.called) for (const n of names) called.set(u, (called.get(u) ?? new Set()).add(n));
  }
  return [...findings, ...staleRows(route, { seen, called }, { rows })];
}

describe("Control sweep plants", () => {
  it("a clean page reports nothing in any state or viewport", async () => {
    expect((await sweepAll(routeOf(<Clean />), RUNS)).map(formatFinding)).toEqual([]);
  });

  it("a marked dialog's unmarked children inherit its id", async () => {
    const ui = (
      <Clean>
        <div role="dialog" data-oi-control="shell#manage-creators"><button type="button">Close</button><input aria-label="Name" /></div>
      </Clean>
    );
    expect((await sweepAll(routeOf(ui), [["loaded", "desktop"]])).map(formatFinding)).toEqual([]);
  });

  it.each(PLANTS)("$problem: $name is reported once per planted element", async ({ problem, state = "loaded", targets, detail, ui, route, rows }) => {
    const found = await sweepAll(route ?? routeOf(ui), [[state, "desktop"]], rows);
    expect(found.map((f) => [f.problem, f.element]), found.map(formatFinding).join("\n")).toEqual(targets.map((t) => [problem, t]));
    if (detail) expect(found[0].detail).toBe(detail);
  });

  it("every finding kind has a plant", () => {
    expect(new Set(PLANTS.map((p) => p.problem))).toEqual(new Set(PROBLEMS));
  });
});

describe("strict page set", () => {
  const nav = (route: string, ours = false): ControlRow =>
    ({ id: `nav#${route}`, page: "nav", label: route, backs: "none", ...(ours ? { ours: true } : {}) }) as ControlRow;
  const feat = (page: string): ControlRow => ({ id: `${page}#x`, page, label: "x", backs: "none" }) as ControlRow;
  const reg = [
    { pattern: "/a", kind: "tracer" }, { pattern: "/b", kind: "greyed" }, { pattern: "/h", kind: "hidden" },
    { pattern: "/r", kind: "read" }, { pattern: "/u", kind: "alias" },
  ] as const;
  const rows = [nav("/a"), nav("/b"), nav("/h"), nav("/r"), nav("/u"), nav("/elsewhere", true), feat("/a"), feat("/r")];
  const routes = [{ pages: ["/a", "/b", "/r"] }];

  it.each<[string, readonly { pages: readonly string[] }[], readonly ControlRow[], string[]]>([
    ["equal sets", routes, rows, []],
    ["a rendered page left unswept", [{ pages: ["/a", "/b"] }], rows, ["registry page /r is not swept"]],
    ["a swept page that never renders", [{ pages: [...routes[0].pages, "/u"] }], rows, ["swept page /u is not a rendered registry page"]],
    ["rows on a page outside the registry", routes, [...rows, feat("/gone")], ["Control table page /gone is not in the registry"]],
    ["a nav row for a route outside the registry", routes, [...rows, nav("/gone")], ["Control table page /gone is not in the registry"]],
    ["a registry page without a row", routes, rows.filter((r) => r.id !== "nav#/b"), ["registry page /b has no Control table row"]],
    ["pending rows on an alias page", routes, [...rows, feat("/u")], ["Control rows on /u, a page that never renders"]],
    ["pending rows on a hidden page", routes, [...rows, feat("/h")], ["Control rows on /h, a page that never renders"]],
  ])("%s", (_k, r, table, want) => {
    expect(pageSetProblems(r, table, reg)).toEqual(want);
  });
});
