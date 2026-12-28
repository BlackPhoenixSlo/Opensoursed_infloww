export const MANAGER_PLATFORMS = ["fansly", "fanvue", "loyalfans", "privacy"] as const;
export const MIRROR_PLATFORMS = ["fansly", "loyalfans", "privacy"] as const satisfies readonly ManagerPlatform[];

export type ManagerPlatform = (typeof MANAGER_PLATFORMS)[number];
export type ManagerFlag = `${ManagerPlatform}_manager`;
export type FeatureFlag = ManagerFlag | "leak_tracker";
export type FeatureFlags = Record<FeatureFlag, boolean>;

export const managerFlag = (p: ManagerPlatform): ManagerFlag => `${p}_manager`;
export const MANAGER_FLAGS: readonly ManagerFlag[] = MANAGER_PLATFORMS.map(managerFlag);
export const FEATURE_FLAGS: readonly FeatureFlag[] = [...MANAGER_FLAGS, "leak_tracker"];

export const NO_FLAGS = Object.fromEntries(FEATURE_FLAGS.map((f) => [f, false])) as FeatureFlags;
