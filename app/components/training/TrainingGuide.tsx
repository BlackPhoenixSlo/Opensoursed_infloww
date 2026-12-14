"use client";


import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft, ArrowRight, BarChart3, ChevronRight, ClipboardCheck, GraduationCap, MessagesSquare, Rocket,
} from "lucide-react";
import type { ReactNode } from "react";

import { useTrainingCatalog } from "@/lib/training";
import { cn } from "@/lib/utils";
import g from "./guide.module.css";
import s from "./training.module.css";

type Group = "start" | "chatter" | "trainer";
interface Section {
  id: string;
  group: Group;
  title: string;
  lead: string;
  picture?: ReactNode;
  steps?: ReactNode[];
  tip?: ReactNode;
  go?: { label: string; href: string };
}

const M = ({ n }: { n: number }) => <span className={g.mark} aria-label={`Step ${n}`}>{n}</span>;

function Screen({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className={g.mock} role="img" aria-label={`Picture: ${title}`}>
      <div className={g.mockBar}><i /><i /><i /><span className="ml-2">{title}</span></div>
      <div className={g.mockIn}>{children}</div>
    </div>
  );
}

const Bars = ({ v }: { v: [string, number][] }) => (
  <div className={g.bars}>
    {v.map(([k, n]) => (
      <span key={k} className="contents">
        <span className="text-[12px]">{k}</span>
        <span className={g.bar}><span style={{ width: `${n}%` }} /></span>
      </span>
    ))}
  </div>
);

const GROUP_NAME: Record<Group, string> = { start: "Start here", chatter: "For chatters", trainer: "For trainers" };

export const SECTIONS: Section[] = [
  {
    id: "overview", group: "start", title: "How Training works",
    lead: "Chatters practise on fans copied from real OnlyFans chats: they chat, sell sets, and get a score and a report. Nothing is sent to OnlyFans and no real fan sees it.",
  },
  {
    id: "start", group: "chatter", title: "Start practicing",
    lead: "One button. Or pick the kind of fan you want to practise on. Each one is a real fan from your creators' chats.",
    picture: (
      <Screen title="Training: Practice">
        <div className={cn(g.row, g.between)}><strong>Practice</strong><span className={g.row}><span className={g.btn}>Start practice</span><M n={1} /></span></div>
        <span className={g.label}>Or pick a fan <M n={2} /></span>
        <div className={g.row}><span className={cn(g.chip, g.chipOn)}>A fan ready to spend</span><span className={g.chip}>He wants it cheaper</span><span className={g.chip}>Thinks you&apos;re a bot</span></div>
        <div className={g.row}><span>☐ Harder: hide his mood</span><M n={3} /></div>
        <div className={g.pane}><span className={g.label}>From your trainer <M n={4} /></span><span>He wants it cheaper · no mood meter</span></div>
      </Screen>
    ),
    steps: [
      <>Press <strong>Start practice</strong>. You get the next real fan you haven&apos;t had yet, easy ones first.</>,
      <>Or pick a situation: <strong>Start here</strong>, <strong>Tricky</strong> or <strong>Hard</strong>. One click starts the chat.</>,
      <>Want it harder? Tick <strong>Harder: hide his mood</strong> and read him yourself.</>,
      <>Practice your trainer set for you shows on top under <strong>From your trainer</strong>. <strong>Practice a shift</strong> at the bottom gives you several fans at once.</>,
    ],
    go: { label: "Start practice", href: "/training" },
  },
  {
    id: "chat", group: "chatter", title: "Chat and sell",
    lead: "Write as the creator, just like on OnlyFans. Sell sets from the practice vault when he is ready.",
    picture: (
      <Screen title="Practice chat">
        <div className={cn(g.row, g.between)}><strong>Jake</strong><span className={g.row}><span className={g.btnLink}>Skip Wait</span><M n={4} /><span className={g.btnLink}>End and Score</span></span></div>
        <div className={g.pane}>
          <span className={g.them}>hey gorgeous, long day 😩</span>
          <span className={g.me}>aw no 😢 tell me about it</span>
          <span className={g.set}><span className={g.thumb} /> 3 photos · $25 <span className={g.ok}>Bought</span></span>
        </div>
        <div className={g.row}><span className={g.input}>Write to him…</span><M n={1} /></div>
        <div className={g.row}><span className={cn(g.btn, g.btnGrey)}>Scripts</span><M n={3} /><span className={g.btn}>PPV</span><M n={2} /><span className={cn(g.btn, g.btnGrey)}>Hint</span><M n={5} /></div>
      </Screen>
    ),
    steps: [
      <>Type in the box and press <strong>Send</strong>. He answers after a short, human pause.</>,
      <>To sell, press <strong>PPV</strong>, pick pieces from the vault, set a price and send. He buys or passes.</>,
      <><strong>Scripts</strong> holds your agency&apos;s practice scripts. <strong>Send all in order</strong> sends a whole block.</>,
      <><strong>Skip Wait</strong> makes him answer now.</>,
      <>Stuck? <strong>Hint</strong> gives one tip. Hints used show on your report.</>,
    ],
    go: { label: "Start practice", href: "/training" },
  },
  {
    id: "meter", group: "chatter", title: "Read his mood",
    lead: "The mood meter shows how he feels right now, measured against real fans. It moves after each of his replies. It never says why: working that out is the skill.",
    picture: (
      <Screen title="Practice chat: the mood meter">
        <div className={g.pane}>
          <div className={cn(g.row, g.between)}><span className={g.mood}>Warming up</span><M n={1} /></div>
          <Bars v={[["Ready to buy", 62], ["Staying", 70], ["Desire", 48], ["Trust", 80]]} />
          <span className="self-end"><M n={2} /></span>
        </div>
        <div className={g.pane}><span className="text-[12px] text-[var(--ink-2)]">Mood hidden: read him yourself.</span><span className="self-end"><M n={3} /></span></div>
      </Screen>
    ),
    steps: [
      <>His <strong>mood</strong> in one word: <strong>turned on</strong>, <strong>warming up</strong>, <strong>cooling off</strong>, <strong>unsure</strong> or <strong>annoyed</strong>. Each colour and word was measured on real fans: turned-on fans bought about twice as often as cooling-off ones.</>,
      <>Four bars, each with a word (low, okay, high): <strong>ready to buy</strong>, <strong>staying</strong> (will he keep talking), <strong>desire</strong> and <strong>trust</strong>. Offer when ready and desire are high; if trust drops, stop selling and listen.</>,
      <>A trainer (or the Harder switch) can hide the meter. Then you read him on your own.</>,
    ],
    tip: <><b>Good habit:</b> before you send a set, look at the bars. A set sent while trust is low is usually passed on.</>,
  },
  {
    id: "report", group: "chatter", title: "Learn from the report",
    lead: "Press End and Score. The report shows your score and, more useful, exactly where the chat turned and what to send instead.",
    picture: (
      <Screen title="Your report">
        <div className={g.row}><span className={g.score}>78</span><M n={1} /><span className="ml-2 text-[13px]">You made <strong>$45</strong> · 2 of 3 sets bought</span></div>
        <div className={g.pane}>
          <span className={g.label}>How his mood moved <M n={2} /></span>
          <svg className={g.line} viewBox="0 0 200 46" preserveAspectRatio="none" aria-hidden>
            <polyline points="0,38 30,32 60,24 90,28 120,14 150,20 200,8" fill="none" stroke="var(--blue)" strokeWidth="2.5" />
            <circle cx="90" cy="28" r="4" fill="var(--orange)" />
          </svg>
        </div>
        <div className={g.turn}>
          <span className={g.label}>Turning point <M n={3} /></span>
          <div>You sent a $40 set before he warmed up: he cooled off.</div>
          <div className={g.better}>Better: “what would you want me wearing if you were here? 😏”</div>
        </div>
        <div className={g.row}><span className={g.chip}>Beat the real chatter ✓</span><M n={4} /></div>
      </Screen>
    ),
    steps: [
      <>Your <strong>score</strong> out of 100, what you made and how many sets he bought.</>,
      <><strong>How his mood moved</strong> across the whole chat.</>,
      <>Each <strong>turning point</strong>: where he warmed or cooled, and for each drop a better reply you could have sent.</>,
      <>On a real fan, what the real chatter made from him, and a badge if you beat it.</>,
    ],
    tip: <><b>Read the turning points, not only the score.</b> The better reply is the fastest thing to learn from.</>,
  },
  {
    id: "team", group: "trainer", title: "Your team",
    lead: "The Team tab shows every chatter you train, their scores, and whether they're ready for live chats.",
    picture: (
      <Screen title="Training: Team tab">
        <div className={cn(g.row, g.between)}><strong>Team</strong><span className={g.row}><span className={cn(g.btn, g.btnGrey)}>Add Trainees</span><M n={4} /></span></div>
        <table className={g.table}>
          <thead><tr><th>Name <M n={1} /></th><th>Avg</th><th>Live chats</th><th /></tr></thead>
          <tbody>
            <tr><td className={g.btnLink}>Tom</td><td>72</td><td><span className={cn(g.tag, g.tagNo)}>Not yet</span></td><td><span className={g.btnLink}>Give Practice</span> <M n={2} /> <span className={g.btnLink}>Play the Fan</span> <M n={3} /></td></tr>
            <tr><td className={g.btnLink}>Jess</td><td>81</td><td><span className={cn(g.tag, g.tagYes)}>Ready</span></td><td><span className={g.btnLink}>Give Practice</span></td></tr>
          </tbody>
        </table>
      </Screen>
    ),
    steps: [
      <>Click a <strong>name</strong> for their page: skills, mistakes they repeat, recent chats. <strong>Ready</strong> means 5 scored chats, a 70+ average, 2 real fans passed and no selling mistakes lately.</>,
      <><strong>Give Practice</strong>: pick the fan they should practise on, hide the mood if you want, add a note. It shows on top of their Practice screen.</>,
      <><strong>Play the Fan</strong>: you write the fan&apos;s lines yourself and press He Buys or He Passes on each set.</>,
      <>Owner: <strong>Add Trainees</strong> adds logins in bulk (name, username, password per line). Under the table, <strong>Results</strong> lists every chat, and <strong>Coach a real chat</strong> builds the same report on a real conversation.</>,
    ],
    go: { label: "Open the Team tab", href: "/training?tab=team" },
  },
  {
    id: "watch", group: "trainer", title: "Watch and leave notes",
    lead: "Open any trainee's chat while it runs. You see what they can't: why his mood moved and whether he was ready to buy.",
    picture: (
      <Screen title="Watching Tom live">
        <div className={g.timer}>● Watching <strong>Tom</strong> live <span className="ml-auto"><M n={1} /></span></div>
        <div className={g.pane}>
          <span className={g.them}>idk you seem like everyone else here</span>
          <span className="text-[11px] text-[var(--ink-2)]">Trust ↓ · not ready to buy <M n={2} /></span>
        </div>
        <div className={g.pane}>
          <span className={g.label}>Notes <M n={3} /></span>
          <span>“Ask about him before any offer.”</span>
        </div>
      </Screen>
    ),
    steps: [
      <>Open a chat that is still going, from the Team tab (Results) or the chatter&apos;s page. New messages appear within seconds.</>,
      <>Under his replies you see his mood and whether he was ready to buy. The meter shows the reasons.</>,
      <>Open the <strong>Notes</strong> tab to note the whole chat or one line. Only trainers see notes.</>,
    ],
  },
  {
    id: "hiring", group: "trainer", title: "Hire with a test link",
    lead: "Send applicants one link. Everyone takes the same 15-minute chat, and their scores line up so you can pick the best.",
    picture: (
      <Screen title="Training: Hiring tab">
        <div className={g.row}><span className={g.input}>December chatters</span><span className={g.chip}>Up to 20</span><span className={g.btn}>Make Link</span><M n={1} /></div>
        <div className={cn(g.row, g.between, g.pane)}>
          <span><strong>December chatters</strong> <span className="text-[12px] text-[var(--ink-2)]">Open · 3 of 20 used</span></span>
          <span className={g.row}><span className={cn(g.btn, g.btnGrey)}>Copy Link</span><M n={2} /><span className={cn(g.btn, g.btnGrey)}>Switch Off</span></span>
        </div>
        <table className={g.table}>
          <thead><tr><th>Applicant <M n={3} /></th><th>Score</th><th>Sales</th></tr></thead>
          <tbody>
            <tr><td>Sam · via link · @sam</td><td><span className={cn(g.tag, g.tagYes)}>84</span></td><td>$65</td></tr>
            <tr><td>Lee · via link</td><td><span className={cn(g.tag, g.tagNo)}>61</span></td><td>$20</td></tr>
          </tbody>
        </table>
      </Screen>
    ),
    steps: [
      <>Name the link, set how many applicants it takes, and press <strong>Make Link</strong>.</>,
      <>Press <strong>Copy Link</strong> and send it. Applicants open it with no login, type their name and contact, and take the test once.</>,
      <>Results land in the table, best first, with what they sold. Click to read their chat.</>,
    ],
    tip: <><b>Good to know:</b> a link works for 7 days. <b>Switch Off</b> stops it at once. Applicants never see the score, your scripts or the CRM.</>,
    go: { label: "Open the Hiring tab", href: "/training?tab=hiring" },
  },
];

const MAP: { id: string; icon: typeof MessagesSquare; title: string; text: string }[] = [
  { id: "start", icon: MessagesSquare, title: "1. Practise", text: "Press Start practice and chat with a real fan copy." },
  { id: "report", icon: BarChart3, title: "2. Learn", text: "Get a score and see where the chat turned." },
  { id: "start", icon: ClipboardCheck, title: "3. Practise what you miss", text: "Your trainer sets practice on your weak spots." },
  { id: "team", icon: Rocket, title: "4. Go live", text: "Pass four checks and you're Ready for live chats." },
];

function Overview({ open, trainer }: { open: (id: string) => void; trainer: boolean }) {
  return (
    <>
      <div className={g.map}>
        {MAP.map((m, i) => (
          <button key={m.title} type="button" className={g.mapCard} onClick={() => open(trainer || m.id !== "team" ? m.id : "start")}>
            <span className={g.mapIcon}><m.icon aria-hidden className="size-5" /></span>
            <span className={g.mapTitle}>{m.title}</span>
            <span className={g.mapText}>{m.text}</span>
            {i < MAP.length - 1 && <ChevronRight aria-hidden className={cn(g.mapArrow, "size-5")} />}
          </button>
        ))}
      </div>
      <div className={g.roles}>
        <div className={g.role}><div className={g.roleName}>Trainee</div><div className={g.roleText}>Training only: practice, shifts, their reports. Nothing else in the CRM opens.</div></div>
        <div className={g.role}><div className={g.roleName}>Trainer / Admin</div><div className={g.roleText}>Plus the Team and Hiring tabs: give practice, play the fan, watch, notes and real-chat coaching.</div></div>
        <div className={g.role}><div className={g.roleName}>Owner</div><div className={g.roleText}>Plus adding trainees in bulk and applicant logins.</div></div>
      </div>
      <p className={g.tip}><b>Roles</b> are set in Settings → Role Settings. Press Next to go through the guide: it takes two minutes.</p>
    </>
  );
}

export default function TrainingGuide({ section }: { section: string }) {
  const router = useRouter();
  const catalog = useTrainingCatalog().data;
  const trainer = !!catalog && catalog.me.role !== "trainee";
  const list = SECTIONS.filter((x) => x.group !== "trainer" || trainer);
  const idx = Math.max(0, list.findIndex((x) => x.id === section));
  const cur = list[idx];
  const open = (id: string) => router.replace(`/training?guide=${encodeURIComponent(id)}`, { scroll: false });
  const groups = (["start", "chatter", "trainer"] as Group[]).filter((k) => list.some((x) => x.group === k));
  return (
    <div className={g.wrap}>
      <div className={g.top}>
        <div>
          <Link href="/training" className={s.backLink}><ArrowLeft aria-hidden />Training</Link>
          <h1 className={g.title}>How to use Training</h1>
          <p className={g.lede}>A step-by-step guide. The numbers on each picture match the steps beside it.</p>
        </div>
        <GraduationCap aria-hidden className="size-10 text-[var(--blue)]" />
      </div>
      <div className={g.grid}>
        <nav className={g.nav} aria-label="Guide sections">
          {groups.map((k) => (
            <div key={k} className={g.navGroup}>
              <p className={g.navHead}>{GROUP_NAME[k]}</p>
              {list.map((x, i) => x.group === k && (
                <button key={x.id} type="button" className={cn(g.navItem, i === idx && g.navOn)} aria-current={i === idx ? "step" : undefined}
                  onClick={() => open(x.id)}>
                  <span className={g.navNum}>{i + 1}</span>{x.title}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <section className={g.card} aria-labelledby="guide-title">
          <p className={g.kicker}>{GROUP_NAME[cur.group]} · {idx + 1} of {list.length}</p>
          <h2 id="guide-title" className={g.h2}>{cur.title}</h2>
          <p className={g.sub}>{cur.lead}</p>
          {cur.id === "overview" ? <Overview open={open} trainer={trainer} /> : (
            <div className={g.body}>
              {cur.picture}
              <div>
                <ol className={g.steps} aria-label="Steps">
                  {(cur.steps ?? []).map((st, i) => <li key={i} className={g.step}><M n={i + 1} /><span>{st}</span></li>)}
                </ol>
                {cur.tip && <p className={g.tip}>{cur.tip}</p>}
                {cur.go && <Link href={cur.go.href} className={cn(s.btn, s.btnBlue, s.btnSm, "mt-5")}>{cur.go.label}<ChevronRight aria-hidden /></Link>}
              </div>
            </div>
          )}
          <div className={g.foot}>
            <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} disabled={idx === 0} onClick={() => open(list[idx - 1].id)}>
              <ArrowLeft aria-hidden />Back
            </button>
            <span className={g.dots} aria-hidden>{list.map((x, i) => <span key={x.id} className={cn(g.dot, i === idx && g.dotOn)} />)}</span>
            {idx < list.length - 1 ? (
              <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} onClick={() => open(list[idx + 1].id)}>
                Next: {list[idx + 1].title}<ArrowRight aria-hidden />
              </button>
            ) : <Link href="/training" className={cn(s.btn, s.btnBlue, s.btnSm)}>Start training<ArrowRight aria-hidden /></Link>}
          </div>
        </section>
      </div>
    </div>
  );
}
