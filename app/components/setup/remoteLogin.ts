import type { ProxyChoice } from "@/components/setup/creatorFlow";

export type RemoteLoginState = "starting" | "typing" | "challenge" | "otp" | "capturing" | "done" | "error" | "cancelled";

export interface RemoteLoginStatus {
  id: string;
  backend: string;
  state: RemoteLoginState;
  message: string;
  error: string | null;
  account_id: string | null;
  moved_account_id?: string | null;
  moved_ready?: boolean;
  session_file: string | null;
  proxy: ProxyChoice["type"];
  proxy_label: string;
  live_view_url: string | null;
  expires_at: number;
}

export const TERMINAL = new Set(["done", "error", "cancelled"]);
export const stateText = (site: string): Record<string, string> => ({
  starting: "Starting the remote browser (about 10 to 20 seconds)…",
  typing: `Entering the email and password on ${site}…`,
  challenge: `${site} is showing a verification check. Solve it in the live view.`,
  otp: `${site} is asking for the 2FA code. Enter it within about 4 minutes, below or in the live view.`,
  capturing: "Signed in. Saving the session…",
});
export const RETRY_AFTER_MS = 5_000;
export type RetryMode = "fill" | "check";
export const RETRY_LABEL: Partial<Record<RemoteLoginState, string>> = {
  typing: "Fill login again",
  challenge: "Check if signed in",
};
export const RETRY_MODE: Partial<Record<RemoteLoginState, RetryMode>> = {
  typing: "fill",
  challenge: "check",
};
export const jobPath = (id: string) => `/admin/login/remote/${encodeURIComponent(id)}`;
