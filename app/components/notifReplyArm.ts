export interface ReplyArm {
  armed: boolean;
  draft: string;
}

export type ReplyArmAction =
  | { type: "focus" }
  | { type: "type"; text: string };

export const REPLY_IDLE: ReplyArm = { armed: false, draft: "" };

export function replyArmReducer(s: ReplyArm, a: ReplyArmAction): ReplyArm {
  switch (a.type) {
    case "focus":
      return s.armed ? s : { ...s, armed: true };
    case "type":
      return s.armed && s.draft === a.text ? s : { armed: true, draft: a.text };
  }
}
