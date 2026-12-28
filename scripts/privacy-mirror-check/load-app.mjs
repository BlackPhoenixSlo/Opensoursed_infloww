import { register } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const APP = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../app") + path.sep;

register(
  "data:text/javascript," +
    encodeURIComponent(`
import fs from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
const APP = ${JSON.stringify(APP)};
export async function resolve(s, c, next) {
  if (s.startsWith("@/lib/plugins.generated")) s = "@/lib/noPlugins";
  if (s.startsWith("@/")) s = pathToFileURL(APP + s.slice(2)).href;
  else if (s.startsWith(".") && c.parentURL?.startsWith("file:")) s = new URL(s, c.parentURL).href;
  if (s.startsWith("file:") && !/\\.[cm]?[jt]sx?$/.test(s))
    for (const ext of [".ts", "/index.ts"]) if (fs.existsSync(fileURLToPath(s + ext))) { s += ext; break; }
  return next(s, c);
}`),
);

export const loadApp = (file) => import(pathToFileURL(APP + file).href);
