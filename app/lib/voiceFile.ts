// OF's own recorder order; OF refused audio/mp4 .m4a (signed/create 400 "Invalid file type"), so anything else is re-encoded to WAV. mp3/ogg/wav accepted is assumed.
export const VOICE_TYPES: Readonly<Record<string, string>> = { "audio/mpeg": "mp3", "audio/ogg": "ogg", "audio/wav": "wav" };
const MAX_CONVERT_BYTES = 16 * 1024 * 1024;
const MAX_CONVERT_SECONDS = 10 * 60;
const WAV = "audio/wav";
export const VOICE_WAV_RATE = 16_000;
export const bareType = (t: string) => t.split(";")[0].trim().toLowerCase();

export function wavBytes(samples: Float32Array, rate: number): ArrayBuffer {
  const out = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const ascii = (at: number, s: string) => [...s].forEach((c, i) => out.setUint8(at + i, c.charCodeAt(0)));
  ascii(0, "RIFF");
  out.setUint32(4, 36 + samples.length * 2, true);
  ascii(8, "WAVE");
  ascii(12, "fmt ");
  out.setUint32(16, 16, true);
  out.setUint16(20, 1, true);
  out.setUint16(22, 1, true);
  out.setUint32(24, rate, true);
  out.setUint32(28, rate * 2, true);
  out.setUint16(32, 2, true);
  out.setUint16(34, 16, true);
  ascii(36, "data");
  out.setUint32(40, samples.length * 2, true);
  samples.forEach((v, i) => {
    const c = Math.max(-1, Math.min(1, v));
    out.setInt16(44 + i * 2, c < 0 ? c * 0x8000 : c * 0x7fff, true);
  });
  return out.buffer;
}

export function refusedAudio(file: File): boolean {
  const type = bareType(file.type);
  return type.startsWith("audio/") && !Object.hasOwn(VOICE_TYPES, type);
}
export const NO_DECODER = "this browser cannot convert audio";
async function readDuration(file: File): Promise<number> {
  const media = new Audio();
  const url = URL.createObjectURL(file);
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await new Promise<number>((resolve, reject) => {
      const unavailable = () => reject(new Error("Unable to read audio duration"));
      const read = () => {
        if (Number.isFinite(media.duration)) resolve(media.duration);
      };
      media.preload = "metadata";
      media.onerror = unavailable;
      media.ondurationchange = read;
      media.onloadedmetadata = () => {
        // MediaRecorder WebM may omit duration; seeking past the end lets the browser discover it.
        if (media.duration === Infinity) media.currentTime = Number.MAX_SAFE_INTEGER;
        read();
      };
      timeout = setTimeout(unavailable, 3000);
      media.src = url;
    });
  } finally {
    clearTimeout(timeout);
    media.onloadedmetadata = media.ondurationchange = media.onerror = null;
    media.removeAttribute("src");
    media.load();
    URL.revokeObjectURL(url);
  }
}

export async function voiceFile(file: File): Promise<File> {
  if (!refusedAudio(file)) return file;
  if (file.size > MAX_CONVERT_BYTES) throw new Error("Audio is too large to convert (16 MB maximum)");
  const w = globalThis as unknown as { OfflineAudioContext?: typeof OfflineAudioContext; webkitOfflineAudioContext?: typeof OfflineAudioContext };
  const Ctx = w.OfflineAudioContext ?? w.webkitOfflineAudioContext;
  if (!Ctx) throw new Error(NO_DECODER);
  const duration = await readDuration(file);
  const tooLong = "Audio is too long to convert (10 minutes maximum)";
  if (duration > MAX_CONVERT_SECONDS) throw new Error(tooLong);
  const audio = await new Ctx(1, 1, VOICE_WAV_RATE).decodeAudioData(await file.arrayBuffer());
  if (audio.duration > MAX_CONVERT_SECONDS) throw new Error(tooLong);
  const n = audio.numberOfChannels;
  let mono = audio.getChannelData(0);
  if (n > 1) {
    mono = new Float32Array(audio.length);
    for (let c = 0; c < n; c++) audio.getChannelData(c).forEach((v, i) => (mono[i] += v / n));
  }
  return new File([wavBytes(mono, audio.sampleRate)], `${file.name.replace(/\.[^.]*$/, "")}.${VOICE_TYPES[WAV]}`, { type: WAV });
}
