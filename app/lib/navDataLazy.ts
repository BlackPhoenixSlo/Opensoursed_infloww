import { lazyModule } from "@/lib/lazyModule";

export const navDataMod = lazyModule(() => import("@/lib/navData"));
