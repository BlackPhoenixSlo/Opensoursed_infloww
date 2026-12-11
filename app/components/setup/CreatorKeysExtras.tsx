"use client";

import KeysCard from "@/components/setup/KeysCard";
import ManagedAgencyKeysCard from "@/components/setup/ManagedAgencyKeysCard";

export default function CreatorKeysExtras() {
  return (
    <div className="mt-4 space-y-6">
      <ManagedAgencyKeysCard />
      <KeysCard />
    </div>
  );
}
