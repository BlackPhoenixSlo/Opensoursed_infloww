import REGISTRY from "./perfKinds.json";

type Meta = Record<string, unknown>;
type Spec = string | readonly string[];

const KINDS: Record<string, Record<string, Spec>> = REGISTRY.kinds;
const GLOBAL: Record<string, Spec> = REGISTRY.global;
const ROUTES = new Set<string>(REGISTRY.routes);
const PHASES = new Set<string>(REGISTRY.phases);
const BULK = new Set(Object.entries(REGISTRY.class as Record<string, string>).filter(([, c]) => c === "bulk").map(([k]) => k));
const ERR_NAMES = Object.entries(REGISTRY.errName).map(([name, rx]) => [name, new RegExp(rx, "i")] as const);
const ERR_VALUES = new Set([...Object.keys(REGISTRY.errName), "other"]);
const ID = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
const RID = /^(?=[0-9a-f]*[a-f])(?:[0-9a-f]{10}|[0-9a-f]{16})$/;
const JSFILE = /^[A-Za-z0-9_.$-]+\.(?:js|mjs|cjs)$/;
const FNNAME = /^[A-Za-z_$][A-Za-z0-9_$]{0,63}$/;
const UUID = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|t-\d{1,16}-[a-z0-9]{0,8})$/;

export function perfPhaseOk(phase: unknown): boolean {
  return typeof phase === "string" && PHASES.has(phase);
}

export function perfKindOk(kind: string): boolean {
  return Object.hasOwn(KINDS, kind);
}

export function perfKindBulk(kind: string): boolean {
  return BULK.has(kind);
}

export function perfErrName(message: unknown): string {
  if (typeof message === "string") {
    for (const [name, rx] of ERR_NAMES) if (rx.test(message)) return name;
  }
  return "other";
}

export function perfRoute(route: unknown): string | null {
  if (typeof route !== "string" || !route.startsWith("/")) return null;
  const segs = route.split("?", 1)[0].split("#", 1)[0].split("/").slice(1);
  if (segs.length === 1 && segs[0] === "") return "/";
  const head = ROUTES.has(segs[0]) ? segs[0] : "{id}";
  return "/" + [head, ...segs.slice(1).map(() => "{id}")].join("/");
}

function isInt(v: unknown): boolean {
  return Number.isSafeInteger(v);
}

export function perfFits(spec: Spec, v: unknown): boolean {
  if (v === null) return true;
  if (typeof spec !== "string") return spec.includes(v as string);
  switch (spec) {
    case "bool": return typeof v === "boolean";
    case "int": return isInt(v);
    case "num": return typeof v === "number" && Number.isFinite(v) && Math.abs(v) < 2 ** 53;
    case "id":
    case "account": return isInt(v) || (typeof v === "string" && ID.test(v));
    case "uuid": return typeof v === "string" && UUID.test(v);
    case "rid": return typeof v === "string" && RID.test(v);
    case "jsfile": return typeof v === "string" && v.length <= 64 && JSFILE.test(v);
    case "fnname": return typeof v === "string" && FNNAME.test(v);
    case "route": return typeof v === "string";
    default: return false;
  }
}

export function perfMeta(kind: string, meta: Meta | undefined): Meta | undefined {
  if (meta == null) return undefined;
  if (!Object.hasOwn(KINDS, kind)) return {};
  const allowed = KINDS[kind];
  let clean: Meta = {};
  for (const [k, raw] of Object.entries(meta)) {
    const spec = Object.hasOwn(allowed, k) ? allowed[k] : Object.hasOwn(GLOBAL, k) ? GLOBAL[k] : undefined;
    if (spec === undefined) continue;
    const v = spec === "route" ? perfRoute(raw) : spec === "account" && isInt(raw) ? String(raw) : raw;
    if (perfFits(spec, v)) clean[k] = v;
  }
  if (Object.hasOwn(meta, "message") || Object.hasOwn(meta, "errName")) {
    let name = perfErrName(meta.message);
    const sent = meta.errName;
    if (name === "other" && typeof sent === "string" && ERR_VALUES.has(sent)) name = sent;
    clean = { errName: name, ...clean };
  }
  return clean;
}
