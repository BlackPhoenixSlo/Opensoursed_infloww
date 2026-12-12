import { lazyModule } from "@/lib/lazyModule";

export const massMessageComposerMod = lazyModule(() => import("./MassMessageComposer"));
