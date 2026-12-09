import { readPhoto } from "@/components/automations/FullAiTestChatWindows";

export interface TestPic { id: string; label: string; src: string; thumb: string; page: string; credit: string }

const C = "https://upload.wikimedia.org/wikipedia/commons";
const P = "https://commons.wikimedia.org/wiki/File:";

// Hotlinked, never committed: the repo mirrors to public GitHub. Wikimedia serves only standard thumb widths (250/500/960).
export const TEST_PICS: readonly TestPic[] = [
  { id: "soft_uncut", label: "Soft, uncut",
    src: `${C}/thumb/a/a4/An_adult_male%27s_uncircumcised_penis.jpg/500px-An_adult_male%27s_uncircumcised_penis.jpg`,
    thumb: `${C}/thumb/a/a4/An_adult_male%27s_uncircumcised_penis.jpg/250px-An_adult_male%27s_uncircumcised_penis.jpg`,
    page: `${P}An_adult_male%27s_uncircumcised_penis.jpg`, credit: "Abhsn, CC BY-SA 3.0" },
  { id: "hard_uncut", label: "Hard, uncut",
    src: `${C}/thumb/b/b4/27_year_old_erect_penis.jpg/960px-27_year_old_erect_penis.jpg`,
    thumb: `${C}/thumb/b/b4/27_year_old_erect_penis.jpg/250px-27_year_old_erect_penis.jpg`,
    page: `${P}27_year_old_erect_penis.jpg`, credit: "Cockfarm, CC BY-SA 4.0" },
  { id: "hard_cut", label: "Hard, cut",
    src: `${C}/2/2b/Erect_circumcised_human_penis.jpg`,
    thumb: `${C}/thumb/2/2b/Erect_circumcised_human_penis.jpg/250px-Erect_circumcised_human_penis.jpg`,
    page: `${P}Erect_circumcised_human_penis.jpg`, credit: "Anominus13579, CC0" },
  { id: "soft_cut", label: "Soft, cut, shaved",
    src: `${C}/thumb/e/e8/4_inch_circumcised_flaccid_human_penis.JPG/960px-4_inch_circumcised_flaccid_human_penis.JPG`,
    thumb: `${C}/thumb/e/e8/4_inch_circumcised_flaccid_human_penis.JPG/250px-4_inch_circumcised_flaccid_human_penis.JPG`,
    page: `${P}4_inch_circumcised_flaccid_human_penis.JPG`, credit: "Tim2inch, CC BY-SA 3.0" },
  { id: "hairy", label: "Soft, hairy",
    src: `${C}/thumb/a/ab/Asian_penis_with_pubic_hair.jpg/960px-Asian_penis_with_pubic_hair.jpg`,
    thumb: `${C}/thumb/a/ab/Asian_penis_with_pubic_hair.jpg/250px-Asian_penis_with_pubic_hair.jpg`,
    page: `${P}Asian_penis_with_pubic_hair.jpg`, credit: "Nowforever, CC BY-SA 4.0" },
  { id: "cat", label: "Cat (not a dick pic)",
    src: `${C}/thumb/3/3a/Cat03.jpg/960px-Cat03.jpg`,
    thumb: `${C}/thumb/3/3a/Cat03.jpg/250px-Cat03.jpg`,
    page: `${P}Cat03.jpg`, credit: "Fir0002, GFDL 1.2" },
  { id: "face_bust", label: "Bearded face only (statue)",
    src: `${C}/thumb/2/24/Bust_Homer_BM_1825.jpg/960px-Bust_Homer_BM_1825.jpg`,
    thumb: `${C}/thumb/2/24/Bust_Homer_BM_1825.jpg/250px-Bust_Homer_BM_1825.jpg`,
    page: `${P}Bust_Homer_BM_1825.jpg`, credit: "Marie-Lan Nguyen, public domain" },
  { id: "package_statue", label: "Face + dick (statue)",
    src: `${C}/thumb/9/9c/Bronze_Zeus_or_Poseidon_NAMA_X_15161_Athens_Greece.jpg/960px-Bronze_Zeus_or_Poseidon_NAMA_X_15161_Athens_Greece.jpg`,
    thumb: `${C}/thumb/9/9c/Bronze_Zeus_or_Poseidon_NAMA_X_15161_Athens_Greece.jpg/250px-Bronze_Zeus_or_Poseidon_NAMA_X_15161_Athens_Greece.jpg`,
    page: `${P}Bronze_Zeus_or_Poseidon_NAMA_X_15161_Athens_Greece.jpg`, credit: "Jebulon, CC0" },
];

export const picTitle = (p: TestPic): string => `${p.label}: ${p.credit}, Wikimedia Commons`;

export async function loadTestPic(p: TestPic, get: typeof fetch = fetch): Promise<string> {
  let blob: Blob;
  try {
    const r = await get(p.src);
    if (!r.ok) throw new Error(String(r.status));
    blob = await r.blob();
  } catch {
    throw new Error(`Could not load "${p.label}" from Wikimedia.`);
  }
  return readPhoto(new File([blob], `${p.id}.jpg`, { type: blob.type }));
}
