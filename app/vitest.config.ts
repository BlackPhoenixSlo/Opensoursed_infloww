import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";
import { findNonIsolatedJsdomFiles, findNonIsolatedNodeFiles } from "./lib/vitestIsolation";
import { JSDOM_TS } from "./lib/vitestJsdomList";
import { resolveVitestMaxWorkers } from "./lib/vitestWorkers";

// eslint-disable-next-line @typescript-eslint/no-require-imports
const { writePluginBarrel } = require("./lib/pluginBarrel.js") as { writePluginBarrel: (appRoot: string) => string[] };
writePluginBarrel(__dirname);

// CPU-bound jsdom renders: 0.6-2.3 s alone, 5-9.3 s at host load ~90 (measured), past the 5 s default.
const SLOW_JSDOM = [
  "components/chat/Composer.fuScript.test.tsx",
  "components/chat/ComposerFocusKeys.test.tsx",
  "components/chat/ComposerRefusedOffers.test.tsx",
  "components/chat/ComposerToolbar.test.tsx",
  "components/chat/ComposerUpload.test.tsx",
  "components/chat/FanList.test.tsx",
  "components/chat/OutboundTranslation.test.tsx",
  "components/chat/PpvRow.test.tsx",
  "components/chat/TimedMessagePopover.test.tsx",
  "components/growth/ScriptsPage.test.tsx",
  "components/growth/SmartMessagesPage.test.tsx",
  "components/growth/VaultProPage.test.tsx",
  "components/shell/AppShell.test.tsx",
];

const defaultWorkers = resolveVitestMaxWorkers(process.argv, process.env);
const jsdomSet = new Set(JSDOM_TS);
const nodeFast = findNonIsolatedNodeFiles(__dirname, jsdomSet);
const jsdomFast = findNonIsolatedJsdomFiles(__dirname, jsdomSet, new Set(SLOW_JSDOM));

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    globals: true,
    exclude: ["node_modules/**", ".next/**"],
    passWithNoTests: true,
    maxWorkers: defaultWorkers,
    // include lives in the projects: extends: true concatenates arrays, so a root include would pull every file into slow-jsdom too.
    projects: [
      { extends: true, test: { name: "app-node", environment: "node", isolate: false, include: nodeFast } },
      { extends: true, test: { name: "app-node-iso", environment: "node", include: ["**/*.test.ts"], exclude: [...JSDOM_TS, ...nodeFast] } },
      { extends: true, test: { name: "slow-jsdom", setupFiles: ["./vitest.setup.ts"], include: SLOW_JSDOM, testTimeout: 15_000 } },
      { extends: true, test: { name: "ui-jsdom-fast", setupFiles: ["./vitest.setup.ts", "./vitest.setup.fast.ts"], isolate: false, include: jsdomFast } },
      { extends: true, test: { name: "ui-jsdom", setupFiles: ["./vitest.setup.ts"], include: ["**/*.test.tsx", ...JSDOM_TS], exclude: [...SLOW_JSDOM, ...jsdomFast] } },
    ],
  },
  resolve: {
    alias: { "@": resolve(__dirname, ".") },
  },
});
