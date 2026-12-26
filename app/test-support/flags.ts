import { NO_FLAGS, type FeatureFlags } from "@/lib/featureFlags";

export const withFlags = (on: Partial<FeatureFlags> = {}): FeatureFlags => ({ ...NO_FLAGS, ...on });
