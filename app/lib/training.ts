"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext } from "react";

import { csvField } from "@/lib/csv";
import { relay, RelayError } from "@/lib/relay";

const BASE = "/admin/training";

export type TrainingRole = "trainee" | "trainer" | "owner" | "admin" | string;
export type Side = "trainee" | "fan" | "system";
export type PpvStatus = "locked" | "unlocked" | "ignored" | "disputed";
export type VaultId = string;

export interface BlockRef { script: string; n: number }
export interface Option {
  id: string;
  label: string;
  blurb: string;
  custom?: boolean;
  real?: boolean;
  target_cents?: number;
  fan?: CustomFan;
  scenario?: CustomScenario;
}
export interface Slider {
  id: string;
  label: string;
  min: number;
  max: number;
  default: number;
  help?: string;
  low?: string;
  high?: string;
}
export interface Preset { id: string; label: string; values: Record<string, number> }

export interface CustomFan {
  id?: string;
  label: string;
  blurb: string;
  about: string;
  style: string;
  wants: string;
  name: string;
  dials: Record<string, number>;
}

export interface CustomScenario {
  id?: string;
  label: string;
  blurb: string;
  goal: string;
  opening_line: string;
  twist: string;
  fan_type?: string;
  dials?: Record<string, number>;
}
export interface ScriptLine { text: string; free_media?: VaultId[] }
export interface ScriptCard { caption: string; price_cents: number; media: VaultId[]; content_note: string }
export interface ScriptBlock { n: number; wait: string | number; say: ScriptLine[]; card?: ScriptCard }
export interface Script { id: string; blocks: ScriptBlock[] }
export interface VaultItem { id: VaultId; kind: string; label: string; note: string; thumb: string }

export interface Situation {
  id: string;
  group: string;
  label: string;
  line: string;
  options: { scenario: string; fan_type: string | null; label: string; real: boolean }[];
}

export interface Catalog {
  me: { role: TrainingRole; name: string; key?: string };
  situations?: Situation[];
  persona: { name: string; bio: string };
  fan_types: Option[];
  scenarios: Option[];
  sliders: Slider[];
  presets?: Preset[];
  scripts: Script[];
  vault: VaultItem[];
  demo?: { on: boolean; msg_cap: number | null };
}

export interface MeterPoint {
  turn: number;
  mood: string;
  ready: number | null;
  staying: number | null;
  desire: number | null;
  trust: number | null;
  chance: number | null;
}

export interface Moved {
  key: string;
  change: number;
  bars: string[];
}

export interface LiveMeter {
  mood: string;
  ready: number;
  staying: number;
  desire: number;
  trust: number;
  turn: number;
  chance?: number;
  moved?: Moved[];
  line?: { turn: number; mood: string; chance: number }[];
}

export interface FanMood {
  earned_buy: boolean;
  moves: string[];
  point?: MeterPoint;
  moved?: Moved[];
}

export interface Msg {
  id: number | string;
  side: Side;
  text: string;
  media: VaultId[];
  price_cents: number;
  ppv_status: PpvStatus | null;
  block: BlockRef | null;
  created_at: string;
  mood?: FanMood;
}

export type CategoryKey = "grammar" | "natural" | "authenticity" | "sales" | "outcome";
export interface Feedback {
  message_id: number | string | null;
  category: string;
  severity: "good" | "minor" | "major";
  text: string;
  evidence_ids?: (number | string)[];
}
export interface Score {
  total: number;
  categories: Record<CategoryKey, { score: number; note: string }>;
  revenue_cents: number;
  fan_budget_cents: number;
  feedback: Feedback[];
  method: { language: "ai" | "rules"; sales: "jev" | "fan_state" };
  skills?: Record<string, { label: string; opportunities: number; met: number }>;
  stats?: ScoreStats;
  timeline?: TimelineTurn[];
  top_moment?: Feedback | null;
  rubric_version?: number;
  coach?: Coaching;
}

export interface CoachPoint {
  kind: "drop" | "rise";
  turn: number;
  change: number;
  message_ids: (number | string)[];
  her: string[];
  his_before: string[];
  his_after: string[];
  mood_before: string;
  mood_after: string;
  reasons: { key: string; change: number }[];
  better?: string | null;
}
export interface Coaching {
  mood_line: MeterPoint[];
  turning_points: CoachPoint[];
  real: null | { type: string; bought_sets: number; spent_cents: number; ended: string; what_made_him_buy: string;
    what_stopped_him: string; how_it_ended: string; lesson: string; you_cents: number; beat?: boolean };
  money: { you_cents: number; budget_cents: number };
}

export interface ScoreStats {
  messages_sent: number;
  avg_words: number;
  longest_bubble_words: number;
  questions_asked: number;
  ppvs_sent: number;
  ppvs_unlocked: number;
  revenue_cents: number;
  offered_cents: number;
  free_media_sent: number;
  fan_messages: number;
  turns: number;
}

export interface TimelineTurn {
  turn: number;
  message_ids: (number | string)[];
  fan_said: string;
  her_move: "chat" | "block" | "sell";
  expected: string;
  heat: number;
  readiness: number;
  fan_reaction: string;
  ppv_outcomes: { message_id: number | string; price_cents: number; outcome: string }[];
  verdict: "good" | "ok" | "miss";
  why: string;
}

export interface Session {
  id: number | string;
  trainee: string;
  scenario: string;
  fan_type: string;
  difficulty: Record<string, number>;
  status: string;
  writer: string;
  fan_name: string;
  messages: Msg[];
  fan_pending: boolean;
  next_visible_at: string | null;
  score: Score | null;
  goal?: string;
  scenario_label?: string;
  fan_label?: string;
  fan_left?: boolean;
  mine?: boolean;
  hints_used?: number;
  meter?: LiveMeter;
  meter_hidden?: boolean;
  assignment_id?: number;
  live_fan?: string;
  plays_fan?: boolean;
  shift?: { id: string; ends_at: string };
  scoring_stalled?: boolean;
  expired?: boolean;
  hiring?: boolean;
  done?: boolean;
}

export interface SessionRow {
  id: number | string;
  trainee: string;
  scenario: string;
  fan_type: string;
  status: string;
  score_total: number | null;
  created_at: string;
  fan_name?: string;
  scenario_label?: string;
  fan_label?: string;
  last_text?: string;
  last_side?: "trainee" | "fan" | "system";
  last_at?: string;
  fan_pending?: boolean;
  sales_cents?: number;
  mine?: boolean;
  trainee_key?: string;
  supervisor_key?: string | null;
  note_count?: number;
}

export interface Note {
  id: number;
  message_id: number | null;
  text: string;
  author: string;
  mine: boolean;
  created_at: string;
}

export interface TeamPerson {
  key: string;
  name: string;
  role: "owner" | "trainer" | "trainee" | "chatter";
  supervisor_key: string | null;
}
export interface Team { me: string; people: TeamPerson[] }

export interface SessionFilters {
  trainee?: string;
  scenario?: string;
  fan_type?: string;
  status?: "active" | "scored";
  supervised?: boolean;
}

export interface CreateSession {
  scenario?: string;
  fan_type?: string;
  difficulty?: Record<string, number>;
  preset?: string;
  meter_hidden?: boolean;
  assignment?: number;
  live_for?: string;
}

export interface Assignment {
  id: number;
  trainee_key: string;
  scenario: string;
  scenario_label: string;
  fan_type: string | null;
  meter_hidden: boolean;
  note: string | null;
  recheck_of: number | null;
  recheck_of_score?: number | null;
  status: "assigned" | "started" | "done";
  session_id: number | null;
  score_total: number | null;
  created_at: string;
  done_at: string | null;
}
export interface AssignBody {
  trainee_key: string;
  scenario: string;
  fan_type?: string | null;
  meter_hidden?: boolean;
  note?: string;
  recheck_of?: number | null;
}

export interface ChatterPage {
  key: string;
  name: string;
  chats: number;
  scored: number;
  average_last_five: number | null;
  best: number | null;
  skills: Record<string, { label: string; opportunities: number; met: number }>;
  repeat_mistakes: { mistake: string; times: number; chats: number; last_session: number }[];
  ready_checks: Record<"five_scored_chats" | "average_70_last_five" | "two_real_fans_passed" | "no_selling_mistakes_last_three", boolean>;
  real_fan_required?: boolean;
  ready_for_live: boolean;
  real_chatter_beaten?: number;
  last_active: string | null;
  recent: { id: number; scenario: string; scenario_label?: string; score: number | null; at: string }[];
}

export interface TeamReportRow {
  key: string;
  name: string;
  role: TeamPerson["role"];
  supervisor: string | null;
  supervisor_key: string | null;
  chats: number;
  scored: number;
  average_last_five: number | null;
  best: number | null;
  ready_for_live: boolean;
  top_mistake: string | null;
  last_active: string | null;
}
export interface SendBody { text?: string; media?: VaultId[]; price_cents?: number; block?: BlockRef }

export const TRAINING_KEY = ["training"] as const;
export const CATALOG_KEY = [...TRAINING_KEY, "catalog"] as const;
export const SESSIONS_KEY = [...TRAINING_KEY, "sessions"] as const;
export const sessionKey = (id: string) => [...TRAINING_KEY, "session", id] as const;
export const notesKey = (id: string) => [...TRAINING_KEY, "notes", id] as const;
export const TEAM_KEY = [...TRAINING_KEY, "team"] as const;
export const ASSIGNMENTS_KEY = [...TRAINING_KEY, "assignments"] as const;
export const REPORT_KEY = [...TRAINING_KEY, "team-report"] as const;
export const chatterKey = (key: string) => [...TRAINING_KEY, "chatter", key] as const;

export const FAN_POLL_MS = 1500;
export const WATCH_POLL_MS = 3000;

const sessionPath = (id: string) => `${BASE}/sessions/${encodeURIComponent(id)}`;

export interface TrainingPaths {
  session: (id: string) => string;
  sessionKey: (id: string) => readonly unknown[];
  catalog: string;
  catalogKey: readonly unknown[];
}
const DEFAULT_PATHS: TrainingPaths = { session: sessionPath, sessionKey, catalog: `${BASE}/catalog`, catalogKey: CATALOG_KEY };
export const TrainingPathsContext = createContext<TrainingPaths>(DEFAULT_PATHS);
const usePaths = () => useContext(TrainingPathsContext);

export function hirePaths(key: string): TrainingPaths {
  const base = `/hire/${encodeURIComponent(key)}/api`;
  return {
    session: () => `${base}/session`, sessionKey: (id) => ["hire", key, "session", id],
    catalog: `${base}/catalog`, catalogKey: ["hire", key, "catalog"],
  };
}

export function useTrainingCatalog() {
  const p = usePaths();
  return useQuery({ queryKey: p.catalogKey, queryFn: () => relay.get<Catalog>(p.catalog), staleTime: 5 * 60_000 });
}

export function sessionsQuery(f: SessionFilters = {}): string {
  const q = new URLSearchParams();
  if (f.trainee) q.set("trainee", f.trainee);
  if (f.scenario) q.set("scenario", f.scenario);
  if (f.fan_type) q.set("fan_type", f.fan_type);
  if (f.status) q.set("status", f.status);
  if (f.supervised) q.set("supervised", "true");
  const qs = q.toString();
  return qs ? `?${qs}` : "";
}

export function useTrainingSessions(filters: SessionFilters = {}) {
  const qs = sessionsQuery(filters);
  return useQuery({
    queryKey: [...SESSIONS_KEY, qs],
    queryFn: async () => (await relay.get<{ sessions: SessionRow[] }>(`${BASE}/sessions${qs}`)).sessions,
  });
}

export function useTrainingTeam(enabled: boolean) {
  return useQuery({ queryKey: TEAM_KEY, queryFn: () => relay.get<Team>(`${BASE}/team`), enabled });
}

export function useSetSupervisor() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { trainee_key: string; supervisor_key: string | null }) => relay.put(`${BASE}/team/supervisor`, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: TEAM_KEY });
      void qc.invalidateQueries({ queryKey: REPORT_KEY });
      void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
    },
  });
}

export function useAssignments(enabled: boolean, trainee?: string) {
  const qs = trainee ? `?trainee=${encodeURIComponent(trainee)}` : "";
  return useQuery({
    queryKey: [...ASSIGNMENTS_KEY, qs],
    queryFn: async () => (await relay.get<{ assignments: Assignment[] }>(`${BASE}/assignments${qs}`)).assignments,
    enabled,
  });
}

export function useAssign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: AssignBody) => relay.post<{ assignment: Assignment }>(`${BASE}/assignments`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ASSIGNMENTS_KEY }),
  });
}

export function useChatterPage(key: string, enabled = true) {
  return useQuery({
    queryKey: chatterKey(key),
    queryFn: () => relay.get<ChatterPage>(`${BASE}/chatters/${encodeURIComponent(key)}`),
    enabled: enabled && !!key,
  });
}

export function useTeamReport(enabled: boolean) {
  return useQuery({
    queryKey: REPORT_KEY,
    queryFn: async () => (await relay.get<{ rows: TeamReportRow[] }>(`${BASE}/team/report`)).rows,
    enabled,
  });
}

export function teamCsv(rows: TeamReportRow[]): string {
  const cell = (v: unknown) => (v == null ? "" : typeof v === "number" ? csvField(v) : csvField(String(v)));
  const head = ["Name", "Role", "Supervisor", "Chats", "Scored", "Average (last 5)", "Best", "Ready for live", "Top repeat mistake", "Last active"];
  const body = rows.map((r) => [r.name, r.role, r.supervisor, r.chats, r.scored, r.average_last_five, r.best,
    r.ready_for_live ? "yes" : "no", r.top_mistake, r.last_active].map(cell).join(","));
  return [head.join(","), ...body].join("\n") + "\n";
}

export function useTrainingNotes(id: string, enabled: boolean) {
  return useQuery({
    queryKey: notesKey(id),
    queryFn: async () => (await relay.get<{ notes: Note[] }>(`${sessionPath(id)}/notes`)).notes,
    enabled,
  });
}

export function useNoteActions(id: string) {
  const qc = useQueryClient();
  const done = () => {
    void qc.invalidateQueries({ queryKey: notesKey(id) });
    void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
  };
  return {
    add: useMutation({
      mutationFn: (body: { text: string; message_id?: number | null }) => relay.post<{ note: Note }>(`${sessionPath(id)}/notes`, body),
      onSuccess: done,
    }),
    remove: useMutation({ mutationFn: (nid: number) => relay.delete(`${sessionPath(id)}/notes/${nid}`), onSuccess: done }),
  };
}

export function useTrainingSession(id: string) {
  const p = usePaths();
  return useQuery({
    queryKey: p.sessionKey(id),
    queryFn: () => relay.get<Session>(p.session(id)),
    // eslint-disable-next-line local/no-fixed-polling -- the fan's reply is scheduled server-side, no SSE; stops once delivered
    refetchInterval: (q) => {
      const d = q.state.data;
      if (d?.fan_pending || d?.next_visible_at) return FAN_POLL_MS;
      if (d?.status === "scoring" || d?.status === "ending") return WATCH_POLL_MS;
      return d && (d.mine === false || d.live_fan) && d.status === "active" ? WATCH_POLL_MS : false;
    },
  });
}

export function useCreateTrainingSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateSession) => relay.post<Session>(`${BASE}/sessions`, body),
    onSuccess: (s) => {
      qc.setQueryData(sessionKey(String(s.id)), s);
      void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
      void qc.invalidateQueries({ queryKey: ASSIGNMENTS_KEY });
    },
  });
}

export function useTrainingLibrary() {
  const qc = useQueryClient();
  const done = () => void qc.invalidateQueries({ queryKey: CATALOG_KEY });
  return {
    saveFan: useMutation({ mutationFn: (fan: CustomFan) => relay.post(`${BASE}/fans`, fan), onSuccess: done }),
    deleteFan: useMutation({ mutationFn: (id: string) => relay.delete(`${BASE}/fans/${encodeURIComponent(id)}`), onSuccess: done }),
    saveScenario: useMutation({
      mutationFn: (sc: CustomScenario) => relay.post(`${BASE}/scenarios`, sc), onSuccess: done,
    }),
    deleteScenario: useMutation({
      mutationFn: (id: string) => relay.delete(`${BASE}/scenarios/${encodeURIComponent(id)}`), onSuccess: done,
    }),
  };
}

export function useTrainingActions(id: string) {
  const qc = useQueryClient();
  const paths = usePaths();
  const key = paths.sessionKey(id);
  const sessionPath = paths.session;
  const refresh = () => qc.invalidateQueries({ queryKey: key });
  const apply = async (fn: (s: Session | undefined) => Session | undefined) => {
    await qc.cancelQueries({ queryKey: key });
    qc.setQueryData<Session>(key, fn);
  };
  const send = useMutation({
    mutationFn: (body: SendBody) => relay.post<{ message: Msg }>(`${sessionPath(id)}/messages`, body),
    onSuccess: async ({ message }) => {
      await apply((s) => (s ? { ...s, messages: [...s.messages.filter((m) => m.id !== message.id), message] } : s));
      void refresh();
    },
    onError: (e) => { if (e instanceof RelayError && e.status === 409) void refresh(); },
  });
  const fanTurn = useMutation({ mutationFn: () => relay.post(`${sessionPath(id)}/fan-turn`), onSettled: refresh });
  const skipWait = useMutation({ mutationFn: () => relay.post(`${sessionPath(id)}/skip-wait`), onSettled: refresh });
  const end = useMutation({
    mutationFn: () => relay.post<Session>(`${sessionPath(id)}/end`),
    onSuccess: async (s) => {
      await apply(() => s);
      void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
      void qc.invalidateQueries({ queryKey: ASSIGNMENTS_KEY });
    },
  });
  const fanLine = useMutation({
    mutationFn: (body: { text?: string; ppv?: { message_id: number | string; outcome: "unlocked" | "ignored" } }) =>
      relay.post<Session>(`${sessionPath(id)}/fan-line`, body),
    onSuccess: (s) => apply(() => s),
  });
  const hint = useMutation({
    mutationFn: () => relay.post<{ hint: string; route: string; hints_used: number }>(`${sessionPath(id)}/hint`),
    onSuccess: (r) => qc.setQueryData<Session>(key, (s) => (s ? { ...s, hints_used: r.hints_used } : s)),
  });
  return { send, fanTurn, skipWait, end, hint, fanLine };
}

export interface TraineeRow { line: number; name: string; username: string; password: string; error: string | null }

const USERNAME = /^[a-z0-9._-]{3,32}$/;

function csvCells(line: string): string[] {
  const out: string[] = [];
  let cur = "", q = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (q) {
      if (c === '"' && line[i + 1] === '"') { cur += '"'; i++; }
      else if (c === '"') q = false;
      else cur += c;
    } else if (c === '"') q = true;
    else if (c === ",") { out.push(cur); cur = ""; }
    else cur += c;
  }
  out.push(cur);
  return out.map((x) => x.trim());
}

export function parseTrainees(text: string): TraineeRow[] {
  const rows: TraineeRow[] = [];
  const seen = new Set<string>();
  text.split(/\r?\n/).forEach((raw, i) => {
    if (!raw.trim()) return;
    const [name = "", user = "", password = ""] = csvCells(raw);
    if (i === 0 && /^name$/i.test(name) && /user/i.test(user)) return;
    const username = user.toLowerCase();
    const error = !name ? "missing name"
      : !USERNAME.test(username) ? "username must be 3-32 characters: a-z 0-9 . _ -"
        : password.length < 6 ? "password must be at least 6 characters"
          : seen.has(username) ? "username twice in this file" : null;
    seen.add(username);
    rows.push({ line: i + 1, name: name.slice(0, 64), username, password, error });
  });
  return rows;
}

export function addTraineeLogin(r: TraineeRow) {
  return relay.post<{ ok: boolean; employee_id: number }>(`${BASE}/trainees`,
    { username: r.username, password: r.password, display_name: r.name });
}

export interface ShiftSummary {
  shift: string;
  ends_at: string;
  trainee: string;
  chats: { id: number; fan_type: string; fan_name: string | null; status: string; score: number | null; earned_cents: number | null }[];
  average: number | null;
  earned_cents: number;
}

export const shiftKey = (id: string) => [...TRAINING_KEY, "shift", id] as const;

export function useStartShift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { fans: number; minutes: number }) =>
      relay.post<{ shift: string; ends_at: string; sessions: number[] }>(`${BASE}/shifts`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: SESSIONS_KEY }),
  });
}

export function useShift(id: string) {
  return useQuery({ queryKey: shiftKey(id), queryFn: () => relay.get<ShiftSummary>(`${BASE}/shifts/${encodeURIComponent(id)}`), enabled: !!id });
}

export function useEndShift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => relay.post<ShiftSummary>(`${BASE}/shifts/${encodeURIComponent(id)}/end`),
    onSuccess: (r) => {
      qc.setQueryData(shiftKey(r.shift), r);
      void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
      void qc.invalidateQueries({ queryKey: [...TRAINING_KEY, "session"] });
      void qc.invalidateQueries({ queryKey: HIRING_KEY });
    },
  });
}

export interface RealChatCreators { accounts: { id: string; name: string }[] }
export interface RealChats { fans: { fan_id: string; name: string; last_at: string | null; lines: number }[] }
export type RealReview = Coaching & { sets_sent: number; sets_bought: number; turns_read: number; lines_read: number };

export function useTrainingCreators() {
  return useQuery({ queryKey: [...TRAINING_KEY, "creators"], queryFn: () => relay.get<RealChatCreators>(`${BASE}/creators`) });
}

export function useRealChats(accountId: string | null) {
  const qs = `?account_id=${encodeURIComponent(accountId ?? "")}`;
  return useQuery({ queryKey: [...TRAINING_KEY, "real-chats", qs], queryFn: () => relay.get<RealChats>(`${BASE}/real-chats${qs}`), enabled: !!accountId });
}

export function useRealReview() {
  return useMutation({
    mutationFn: (body: { account_id: string; fan_id: string }) => relay.post<{ coach: RealReview }>(`${BASE}/real-review`, body),
  });
}

export interface Applicant {
  id: string;
  trainee_key: string;
  name: string;
  created_at: string;
  session_id: number | null;
  status: "not started" | "in progress" | "done";
  expired?: boolean;
  score: number | null;
  earned_cents: number | null;
  via?: string;
  contact?: string;
}
export const HIRING_KEY = [...TRAINING_KEY, "hiring"] as const;

export interface HiringLink {
  id: string;
  label: string;
  path: string;
  created_at: string;
  expires_at: string;
  max_starts: number;
  starts: number;
  status: "open" | "full" | "expired" | "revoked";
}
export const HIRING_LINKS_KEY = [...TRAINING_KEY, "hiring-links"] as const;

export function useHiringLinks(enabled: boolean) {
  return useQuery({
    queryKey: HIRING_LINKS_KEY, enabled,
    queryFn: () => relay.get<{ links: HiringLink[]; max_starts: number; days: number }>(`${BASE}/hiring/links`),
  });
}

export function useHiringLinkActions() {
  const qc = useQueryClient();
  const done = () => void qc.invalidateQueries({ queryKey: HIRING_LINKS_KEY });
  return {
    create: useMutation({
      mutationFn: (body: { label: string; max_starts: number }) => relay.post<{ link: HiringLink }>(`${BASE}/hiring/links`, body),
      onSuccess: done,
    }),
    revoke: useMutation({ mutationFn: (id: string) => relay.delete(`${BASE}/hiring/links/${encodeURIComponent(id)}`), onSuccess: done }),
  };
}

export interface HireInfo { label: string; minutes: number; open: boolean; reason: string | null; applicant: { name: string; session_id: number | null } | null }

export function useHireInfo(key: string) {
  return useQuery({ queryKey: ["hire", key, "info"], queryFn: () => relay.get<HireInfo>(`/hire/${encodeURIComponent(key)}/api/info`), retry: false });
}

export function useHireStart(key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; contact: string }) =>
      relay.post<{ session: Session }>(`/hire/${encodeURIComponent(key)}/api/start`, body),
    onSuccess: ({ session }) => qc.setQueryData(hirePaths(key).sessionKey(String(session.id)), session),
  });
}

export function useHiring(enabled: boolean) {
  return useQuery({ queryKey: HIRING_KEY, queryFn: () => relay.get<{ applicants: Applicant[]; minutes: number }>(`${BASE}/hiring`), enabled });
}

export function applicantLogin(name: string, rand: () => number = Math.random): { username: string; password: string } {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "").slice(0, 12) || "applicant";
  const pick = (chars: string, n: number) => Array.from({ length: n }, () => chars[Math.floor(rand() * chars.length)]).join("");
  return { username: `hire-${base}-${pick("abcdefghjkmnpqrstuvwxyz23456789", 4)}`, password: pick("ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789", 10) };
}

export function useAddApplicant() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (name: string) => {
      const login = applicantLogin(name);
      await relay.post<{ ok: boolean; chatter_id: string }>(`${BASE}/trainees`,
        { username: login.username, password: login.password, display_name: name, hiring: true });
      return login;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: HIRING_KEY });
      void qc.invalidateQueries({ queryKey: TEAM_KEY });
      void qc.invalidateQueries({ queryKey: REPORT_KEY });
    },
  });
}

export function useFinalizeHiring() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => relay.post<{ applicants: Applicant[]; finalized: number; minutes: number }>(`${BASE}/hiring/finalize`),
    onSuccess: (r) => {
      qc.setQueryData(HIRING_KEY, { applicants: r.applicants, minutes: r.minutes });
      void qc.invalidateQueries({ queryKey: SESSIONS_KEY });
    },
  });
}

export function useStartHiring() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => relay.post<Session>(`${BASE}/hiring/start`),
    onSuccess: (s) => {
      qc.setQueryData(sessionKey(String(s.id)), s);
      void qc.invalidateQueries({ queryKey: HIRING_KEY });
    },
  });
}

