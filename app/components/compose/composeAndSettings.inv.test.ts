import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  buildMassBody,
  fieldAction,
  initMassForm,
  massMessageReducer,
  validateMass,
  type MassAction,
  type MassForm,
} from "./massMessageReducer";
import {
  buildPostBody,
  initPostForm,
  postComposerReducer,
  postFieldAction,
  validatePost,
  type PostAction,
  type PostForm,
} from "./postComposerReducer";
import {
  autoUnsendReducer,
  buildPayload as buildAutoUnsendPayload,
  canSave as canSaveAutoUnsend,
  initialAutoUnsendForm,
  saveBody,
  type AutoClass,
  type AutoUnsendAction,
} from "@/components/settings/autoUnsendForm";
import {
  autoStoriesReducer,
  buildPayload as buildAutoStoriesPayload,
  buildTrigger as buildAutoStoriesTrigger,
  canSubmit as canSubmitAutoStories,
  DEFAULT_FORM as DEFAULT_STORIES_FORM,
  type AutoStoriesAction,
} from "@/components/settings/autoStoriesForm";
import { initPriorityMass, priorityMassReducer } from "@/components/growth/priorityMassForm";
import { amountError } from "@/lib/ofMirrorMoney";
import { ofText } from "@/lib/ofRichText";
import { previewAfterDelete } from "@/lib/threadCache";
import type { OFMessage, VaultMedia } from "@/lib/relay";

const FC_OPTS = { seed: 42, numRuns: Number(process.env.FC_RUNS) || 100 };

const mediaArb = fc
  .tuple(fc.integer({ min: 1, max: 50 }), fc.constantFrom<"photo" | "video">("photo", "video"))
  .map(([id, type]): VaultMedia => ({ id, type } as unknown as VaultMedia));

describe("compose and settings reducers invariants (fast-check)", () => {
  it("massMessageReducer: validateMass === null implies buildMassBody never throws and has valid price/locked_text", () => {
    const actArb: fc.Arbitrary<MassAction> = fc.oneof(
      fc.constantFrom("", "hello fans", "   ").map((v) => fieldAction("text", v)),
      fc.constantFrom("", "0", "3", "15", "99.99", "-5", "abc").map((v) => fieldAction("price", v)),
      fc.boolean().map((v) => fieldAction("lockedText", v)),
      fc.array(mediaArb, { maxLength: 3 }).map((v) => fieldAction("attached", v)),
      fc.boolean().map((on) => ({ type: "setAllModels" as const, on })),
      fc.constantFrom("fans", "following").map((id) => ({ type: "cycleSystem" as const, id })),
    );

    fc.assert(
      fc.property(
        fc.array(actArb, { maxLength: 15 }),
        fc.boolean(),
        fc.boolean(),
        (actions, online, sensitive) => {
          const form: MassForm = actions.reduce(massMessageReducer, initMassForm("acc1"));
          const err = validateMass(form, {
            broadcastCount: 1,
            sensitive,
            sendNow: true,
            schedule: true,
          });
          if (err === null) {
            const body = buildMassBody(form, online);
            expect(typeof body.price).toBe("number");
            expect(Number.isFinite(body.price as number)).toBe(true);
            expect(body.price as number).toBeGreaterThanOrEqual(0);
            if (form.allModels || (body.price as number) === 0) {
              expect(body.locked_text).toBe(false);
            }
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("postComposerReducer: validatePost === null implies buildPostBody never throws and enforces paid-needs-media", () => {
    const actArb: fc.Arbitrary<PostAction> = fc.oneof(
      fc.constantFrom("", "new post", "   ").map((v) => postFieldAction("text", v)),
      fc.constantFrom("", "0", "5", "25", "-1", "abc").map((v) => postFieldAction("price", v)),
      fc.array(mediaArb, { maxLength: 3 }).map((v) => postFieldAction("attached", v)),
      fc.constantFrom("acc1", "acc2").map((id) => ({ type: "setAccount" as const, id })),
      fc.boolean().map((on) => ({ type: "setAllModels" as const, on })),
    );

    fc.assert(
      fc.property(fc.array(actArb, { maxLength: 15 }), fc.boolean(), (actions, paidPage) => {
        const form: PostForm = [{ type: "setAccount" as const, id: "acc1" }, ...actions].reduce(
          postComposerReducer,
          initPostForm(),
        );
        const err = validatePost(form, {
          broadcastCount: 1,
          paidPage,
          postsRefusal: null,
        });
        if (err === null) {
          const body = buildPostBody(form, paidPage);
          const price = body.price as number;
          const mediaFiles = body.media_files as unknown[];
          expect(Number.isFinite(price)).toBe(true);
          expect(price).toBeGreaterThanOrEqual(0);
          if (paidPage) expect(price).toBe(0);
          if (price > 0) expect(mediaFiles.length).toBeGreaterThan(0);
        }
      }),
      { ...FC_OPTS, numRuns: Math.max(FC_OPTS.numRuns, 400) },
    );
  });

  it("autoUnsendForm: canSave implies non-empty policy with hours >= 1 for finite inputs", () => {
    const clsArb = fc.constantFrom<AutoClass>("text", "img", "price");
    const actArb: fc.Arbitrary<AutoUnsendAction> = fc.oneof(
      fc.boolean().map((on) => ({ type: "enabled" as const, on })),
      fc.tuple(clsArb, fc.boolean()).map(([cls, on]) => ({ type: "classOn" as const, cls, on })),
      fc.tuple(clsArb, fc.integer({ min: -5, max: 200 })).map(([cls, hours]) => ({
        type: "hours" as const,
        cls,
        hours,
      })),
    );

    fc.assert(
      fc.property(fc.array(actArb, { maxLength: 15 }), fc.option(fc.integer({ min: 1, max: 99 }), { nil: null }), (actions, ruleId) => {
        const s = actions.reduce(autoUnsendReducer, initialAutoUnsendForm);
        const payload = buildAutoUnsendPayload(s);
        const keys = Object.keys(payload.policy);
        expect(canSaveAutoUnsend(s)).toBe(keys.length > 0);
        for (const h of Object.values(payload.policy)) expect(h).toBeGreaterThanOrEqual(1);
        const body = saveBody(s, ruleId);
        if (!canSaveAutoUnsend(s) && s.enabled) expect(body).toBeNull();
      }),
      FC_OPTS,
    );
  });

  it("autoStoriesForm: canSubmit implies valid per_run, hours_to_live, and trigger bounds", () => {
    const actArb: fc.Arbitrary<AutoStoriesAction> = fc.oneof(
      fc.constantFrom<number | null>(null, 7, 11).map((folderId) => ({
        type: "set" as const,
        patch: { folderId },
      })),
      fc.constantFrom<"clock" | "interval">("clock", "interval").map((mode) => ({
        type: "set" as const,
        patch: { mode },
      })),
      fc.integer({ min: -5, max: 48 }).map((everyHours) => ({
        type: "set" as const,
        patch: { everyHours },
      })),
      fc.integer({ min: -2, max: 10 }).map((perRun) => ({
        type: "set" as const,
        patch: { perRun },
      })),
      fc.integer({ min: -5, max: 48 }).map((hoursToLive) => ({
        type: "set" as const,
        patch: { hoursToLive },
      })),
      fc.constant({ type: "addTime" as const }),
      fc.integer({ min: 0, max: 3 }).map((index) => ({ type: "removeTime" as const, index })),
    );

    fc.assert(
      fc.property(fc.array(actArb, { maxLength: 15 }), (actions) => {
        const s = actions.reduce(autoStoriesReducer, DEFAULT_STORIES_FORM);
        if (canSubmitAutoStories(s)) {
          const payload = buildAutoStoriesPayload(s);
          expect(payload.per_run as number).toBeGreaterThanOrEqual(1);
          expect(payload.hours_to_live as number).toBeGreaterThanOrEqual(0);
          const trig = buildAutoStoriesTrigger(s, 0);
          if ("every_seconds" in trig) {
            expect(trig.every_seconds).toBeGreaterThanOrEqual(3600);
          } else {
            expect(trig.daily_at.length).toBeGreaterThan(0);
          }
        }
      }),
      FC_OPTS,
    );
  });

  it("ofRichText.ofText is idempotent and strips script/iframe tags", () => {
    const fragArb = fc.constantFrom(
      "<p>hello</p>",
      "<b>bold</b>",
      "<i>ital</i>",
      "<script>alert(1)</script>",
      "<iframe src='x'>bad</iframe>",
      "<br>",
      "plain text",
    );
    fc.assert(
      fc.property(fc.array(fragArb, { maxLength: 6 }), (parts) => {
        const raw = parts.join("");
        const once = ofText(raw);
        expect(ofText(once)).toBe(once);
        expect(once.toLowerCase()).not.toContain("<script");
        expect(once.toLowerCase()).not.toContain("<iframe");
      }),
      FC_OPTS,
    );
  });

  it("priorityMassForm clears attached media across setAccount switch", () => {
    const media = [{ id: 101, type: "photo" }] as unknown as VaultMedia[];
    let s = initPriorityMass("acc1");
    s = priorityMassReducer(s, { type: "setAttached", attached: media });
    s = priorityMassReducer(s, { type: "setAccount", id: "acc2" });
    expect(s.attached).toEqual([]);
  });

  it("threadCache.previewAfterDelete keeps reconciled _tempId rows", () => {
    const list = [
      { id: 4, text: "sent", createdAt: "2026-10-01T10:00:00Z", _tempId: -9 },
      { id: 5, text: "deleted", createdAt: "2026-10-01T10:05:00Z" },
    ] as unknown as OFMessage[];
    expect(previewAfterDelete(list, 5)?.id).toBe(4);
  });

  it.fails("counterexample (pinned OF mirror): ofMirrorMoney.amountError accepts '.' (NaN)", () => {
    expect(amountError(".", 20, 500, "USD")).not.toBe("");
  });

  it("autoStoriesForm.canSubmit rejects empty clock time string", () => {
    const s = autoStoriesReducer(
      { ...DEFAULT_STORIES_FORM, folderId: 7, mode: "clock", times: ["09:00"] },
      { type: "setTime", index: 0, value: "" },
    );
    expect(canSubmitAutoStories(s)).toBe(false);
  });
});
