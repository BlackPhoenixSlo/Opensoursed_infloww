export const WHY: Record<string, [string, string]> = {
  spent_before: ["he has spent with you before", "he hasn't spent much with you before"],
  set_n: ["he's had a few sets already", "it's early: few sets so far"],
  bought_here: ["he bought in this chat", "he hasn't bought in this chat yet"],
  fan_n: ["he has written a lot", "he has written little so far"],
  unbought_here: ["no sets left unbought", "sets he left unbought"],
  fan_words: ["he writes long messages", "he writes short messages"],
  acc_acknowledged_feelings: ["you acknowledged how he feels earlier", "you haven't acknowledged how he feels lately"],
  acc_warmth: ["you've been warm", "you haven't been warm"],
  acc_asked_about_him: ["you asked about him earlier", "you haven't asked about him lately"],
  now_asked_about_him: ["you just asked about him", "you didn't ask about him just now"],
  now_acknowledged_feelings: ["you just acknowledged his feelings", "you didn't acknowledge his feelings just now"],
  now_warmth: ["you're warm right now", "you're cool right now"],
  now_flirt: ["your flirting right now", "you aren't flirting right now"],
  now_matched_his_energy: ["you matched his energy", "you didn't match his energy"],
  acc_repeated_herself: ["no repeating", "you repeated yourself"],
  acc_sounds_scripted: ["you haven't sounded scripted", "you sounded scripted"],
  now_answered_no: ["no dodged question", "you dodged his question"],
  now_ignored_him: ["you didn't ignore him", "you just ignored him"],
  fan_words_mean_l: ["he writes long messages", "he writes short messages"],
  last_words_l: ["his last message was long", "his last message was short"],
  fan_q: ["he asks you questions", "he isn't asking questions"],
  fan_emo: ["he uses emojis", "no emojis from him"],
  fan_excl: ["he sounds excited", "no excitement in his words"],
  fan_push: ["he isn't pushing back", "he pushed back (price, freebie or doubt)"],
  now_pushed_sale: ["you didn't push a sale", "you pushed a sale"],
  acc_pushed_sale: ["you haven't been pushing sales", "you've been pushing sales"],
  now_answered_yes: ["you answered his question", "you didn't answer his question"],
  now_sounds_scripted: ["you didn't sound scripted", "you sounded scripted just now"],
};
export const SKIP = new Set(["bought_before", "price"]);

export function reasonWords(key: string, change: number): string | null {
  const k = key.includes(":") ? key.slice(key.lastIndexOf(":") + 1) : key;
  if (SKIP.has(k) || !(k in WHY)) return null;
  return WHY[k][change > 0 ? 0 : 1];
}

export const MOOD: Record<string, { color: string; soft: string; face: string; line: string; fact: string }> = {
  "turned on": { color: "#D6336C", soft: "rgba(214,51,108,0.10)", face: "M9 18 Q15 24 21 18",
    line: "He wants it. A good moment to offer.", fact: "Fans in this mood bought 55% of sets" },
  "warming up": { color: "#E8590C", soft: "rgba(232,89,12,0.10)", face: "M10 18 Q15 22 20 18",
    line: "He likes where this is going.", fact: "Fans in this mood bought 37% of sets" },
  "cooling off": { color: "#5C6B82", soft: "rgba(92,107,130,0.12)", face: "M10 19 L20 19",
    line: "He is drifting. Bring it back to him.", fact: "Fans in this mood bought 27% and went quiet 3× as often" },
  unsure: { color: "#7048E8", soft: "rgba(112,72,232,0.10)", face: "M10 20 Q15 17 20 20",
    line: "He has doubts. Ease off the selling.", fact: "Shows only when he has voiced a doubt" },
  annoyed: { color: "#C92A2A", soft: "rgba(201,42,42,0.10)", face: "M10 21 Q15 16 20 21",
    line: "He is pushing back. Stop and listen.", fact: "Fans in this mood pushed back 8× as often" },
};
const OLD: Record<string, string> = { curious: "cooling off", distant: "cooling off", bored: "cooling off", suspicious: "unsure" };
export function moodOf(word: string | null | undefined) {
  const w = word && (MOOD[word] ? word : OLD[word]);
  return { word: w || "cooling off", ...MOOD[w || "cooling off"] };
}

export const BARS = [
  { key: "ready", label: "Ready to buy" },
  { key: "staying", label: "Staying" },
  { key: "desire", label: "Desire" },
  { key: "trust", label: "Trust" },
] as const;
export type BarKey = (typeof BARS)[number]["key"];

export function barWord(v: number): { word: string; tone: string } {
  return v >= 65 ? { word: "high", tone: "text-ok" } : v >= 35 ? { word: "okay", tone: "text-warn" } : { word: "low", tone: "text-err" };
}

export function MoodFace({ mood, size = 26, className }: { mood: string; size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 30 30" aria-hidden="true" className={className}>
      <circle cx="15" cy="15" r="14" fill="rgba(255,255,255,0.22)" />
      <circle cx="10.5" cy="12.5" r="1.7" fill="#fff" />
      <circle cx="19.5" cy="12.5" r="1.7" fill="#fff" />
      <path d={moodOf(mood).face} stroke="#fff" strokeWidth="2" fill="none" strokeLinecap="round" />
    </svg>
  );
}
