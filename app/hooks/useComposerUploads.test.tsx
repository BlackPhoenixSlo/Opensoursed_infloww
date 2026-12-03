import { afterEach, describe, expect, it, vi } from "vitest";

import { relay } from "@/lib/relay";
import { isUploadable, toAttachments, UPLOAD_ACCEPT, uploadDeadlineMs, uploadErrorText, uploadKind, uploadToVault } from "./useComposerUploads";

const file = (name: string, type: string) => new File(["x"], name, { type });

describe("useComposerUploads helpers", () => {
  it.each([
    ["image/png", "photo"],
    ["image/jpeg", "photo"],
    ["image/gif", "gif"],
    ["video/mp4", "video"],
    ["video/quicktime", "video"],
    ["audio/mpeg", "audio"],
    ["audio/mp4", "audio"],
    ["audio/webm;codecs=opus", "audio"],
    ["audio/wav", "audio"],
    ["text/plain", null],
    ["application/pdf", null],
    ["", null],
  ])("%s → %s", (mime, kind) => {
    expect(uploadKind(mime)).toBe(kind);
    expect(isUploadable(file("f", mime))).toBe(kind != null);
  });

  it("the picker offers images, videos and audio", () => {
    expect(UPLOAD_ACCEPT.split(",")).toEqual(["image/*", "video/*", "audio/*"]);
  });

  it.each([
    ["a.mp3", "audio/mpeg", "audio"],
    ["a.gif", "image/gif", "gif"],
    ["a.jpg", "image/jpeg", "photo"],
  ])("a fresh %s upload claims as %s", (name, mime, type) => {
    const [m] = toAttachments({ ready: true, deduped: false, vault_id: null, send_with: [{ a: 1 }] }, file(name, mime), null);
    expect(m.type).toBe(type);
  });

  it("maps vault ids to attachments with the vault's files and claims to claim attachments", () => {
    const claim = { processId: "p" };
    const media = toAttachments(
      {
        ready: true, deduped: true, vault_id: 7, send_with: [7, claim],
        existing: { type: "photo", files: { thumb: { url: "https://cdn/t.jpg" } } },
      },
      file("a.mp4", "video/mp4"),
      "blob:a",
    );

    expect(media[0]).toMatchObject({ id: 7, type: "photo", files: { thumb: { url: "https://cdn/t.jpg" } }, _localPreview: "blob:a" });
    expect(media[1]).toMatchObject({ type: "video", files: null, _claim: claim, _localPreview: "blob:a" });
    expect(media[1].id).toBeLessThan(0);
  });

  it("claim attachments get distinct ids", () => {
    const resp = { ready: true, deduped: false, vault_id: null, send_with: [{ a: 1 }, { a: 2 }] };
    const [a, b] = toAttachments(resp, file("a.png", "image/png"), null);
    expect(a.id).not.toBe(b.id);
  });

  it("throws the relay's note when the upload is not ready, and when it returns no media", () => {
    expect(() => toAttachments(
      { ready: false, deduped: false, vault_id: null, send_with: [], note: "too large" },
      file("a.png", "image/png"), null,
    )).toThrow("too large");
    expect(() => toAttachments(
      { ready: true, deduped: false, vault_id: null, send_with: [] },
      file("a.png", "image/png"), null,
    )).toThrow("Upload returned no media");
  });

  it("words a failure for the chip: OF's status, a short relay note, else a plain line", () => {
    expect(uploadErrorText('upstream 500: {"error":{"code":0,"message":"boom"}}')).toBe("Upload failed — OnlyFans error 500");
    expect(uploadErrorText(
      'bytes in S3 but claim failed: convert register failed: 400 {"error":{"code":0,"message":"Invalid input.","uid":"u"}}',
    )).toBe("Upload failed — OnlyFans refused the file (Invalid input.)");
    expect(uploadErrorText("convert register failed: 413 nope")).toBe("Upload failed — OnlyFans refused the file (error 413)");
    expect(uploadErrorText("still processing")).toBe("Upload failed — still processing");
    expect(uploadErrorText('{"detail":{"a":1}}')).toBe("Upload failed");
    expect(uploadErrorText("x".repeat(90))).toBe("Upload failed");
    expect(uploadErrorText("")).toBe("Upload failed");
  });
});

describe("uploadToVault", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("gives a hung upload a deadline from its turn: it aborts, fails as timed out, and the Creator's queue moves on", async () => {
    vi.useFakeTimers();
    const signals: Array<AbortSignal | undefined> = [];
    const upload = vi.spyOn(relay, "uploadFile").mockImplementation((...args: unknown[]) => {
      signals.push(args[4] as AbortSignal | undefined);
      return new Promise(() => {});
    });
    const a = file("a.png", "image/png");
    const first = uploadToVault("acct-deadline", a, null).catch((e: Error) => e);
    void uploadToVault("acct-deadline", file("b.png", "image/png"), null).catch(() => undefined);

    await vi.advanceTimersByTimeAsync(uploadDeadlineMs(a.size) - 1);
    expect(upload).toHaveBeenCalledTimes(1);
    expect(signals[0]?.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(1);
    const err = await first;
    expect(err).toBeInstanceOf(Error);
    expect(uploadErrorText((err as Error).message)).toBe("Upload failed — timed out");
    expect(signals[0]?.aborted).toBe(true);
    expect(upload).toHaveBeenCalledTimes(2);
    expect(signals[1]?.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(uploadDeadlineMs(1));
  });

  function mockAudioDuration(duration: number) {
    const revoke = vi.fn();
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = () => "blob:voice";
      static revokeObjectURL = revoke;
    });
    vi.stubGlobal("Audio", class {
      duration = duration;
      onloadedmetadata?: () => void;
      removeAttribute() {}
      load() {}
      set src(_url: string) { this.onloadedmetadata?.(); }
    });
    return revoke;
  }

  it("sends mp3 as is and re-encodes OF-refused audio (m4a) to WAV before upload", async () => {
    const revoke = mockAudioDuration(2);
    const sent: File[] = [];
    vi.spyOn(relay, "uploadFile").mockImplementation((...args: unknown[]) => {
      sent.push(args[1] as File);
      return Promise.resolve({ ready: true, deduped: false, vault_id: null, send_with: [{ a: 1 }] });
    });
    vi.stubGlobal("OfflineAudioContext", class {
      decodeAudioData() {
        return Promise.resolve({ numberOfChannels: 1, length: 2, sampleRate: 16000, getChannelData: () => new Float32Array(2) });
      }
    });
    await uploadToVault("acct-audio", file("v.mp3", "audio/mpeg"), null);
    const [m] = await uploadToVault("acct-audio", file("v.m4a", "audio/mp4"), null);
    vi.unstubAllGlobals();
    expect(sent.map((f) => [f.name, f.type])).toEqual([["v.mp3", "audio/mpeg"], ["v.wav", "audio/wav"]]);
    expect(m.type).toBe("audio");
    expect(revoke).toHaveBeenCalledWith("blob:voice");
  });

  it("rejects oversized conversions before decode, and long audio before decode", async () => {
    const revoke = mockAudioDuration(601);
    const decode = vi.fn(async () => ({ duration: 601 }));
    vi.stubGlobal("OfflineAudioContext", class { decodeAudioData = decode; });
    const large = file("voice.m4a", "audio/mp4");
    Object.defineProperty(large, "size", { value: 16 * 1024 * 1024 + 1 });
    await expect(uploadToVault("acct-caps", large, null)).rejects.toThrow("too large to convert");
    expect(decode).not.toHaveBeenCalled();
    await expect(uploadToVault("acct-caps", file("voice.m4a", "audio/mp4"), null)).rejects.toThrow("too long to convert");
    expect(decode).not.toHaveBeenCalled();
    expect(revoke).toHaveBeenCalledWith("blob:voice");
  });

  it("times out unreadable metadata and releases the URL before decode", async () => {
    vi.useFakeTimers();
    const revoke = mockAudioDuration(NaN);
    const decode = vi.fn();
    vi.stubGlobal("OfflineAudioContext", class { decodeAudioData = decode; });
    const check = expect(uploadToVault("acct-no-duration", file("voice.m4a", "audio/mp4"), null))
      .rejects.toThrow("Unable to read audio duration");
    await vi.advanceTimersByTimeAsync(3000);
    await check;
    expect(decode).not.toHaveBeenCalled();
    expect(revoke).toHaveBeenCalledWith("blob:voice");
  });

  it("allows a big file longer: two minutes plus 50 KB a second", () => {
    expect(uploadDeadlineMs(0)).toBe(120_000);
    expect(uploadDeadlineMs(500 * 1024 * 1024)).toBe(120_000 + 500 * 1024 * 1024 / 50);
  });
});
