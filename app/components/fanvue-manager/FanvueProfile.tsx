"use client";

import type { ReactNode } from "react";

import { IfCard } from "@/components/ui/infloww";
import type { ControlId } from "@/lib/fanvueControls";
import type { MeResp } from "@/lib/fanvueReads";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { FanvueAvatar } from "./FanvueAvatar";
import { InventoryLink } from "./FanvueGenericPages";
import { avatar, DASH, displayName, handle, MeFields, price, useMe, type Field } from "./FanvueMeFields";
import { ReadFrame } from "./ReadFrame";

export function FanvueProfile() {
  const { accountId, q } = useMe();
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <IfCard className="max-w-3xl overflow-hidden">
        <ReadFrame query={q} failed="Couldn't load the profile.">
          {(me) => <Identity me={me} accountId={accountId} />}
        </ReadFrame>
      </IfCard>
      <ContentTabs />
      <DropsCard />
    </div>
  );
}

function Identity({ me, accountId }: { me: MeResp; accountId: string }) {
  const header = proxyImage(me.header, accountId, null, thumbWidth(780));
  return (
    <>
      <div className="-mx-6 -mt-5 h-24 bg-bg-elev-2 lg:h-32">
        {header && <img src={header} alt="" className="size-full object-cover" />}
      </div>
      <div className="-mt-8 flex flex-wrap items-end justify-between gap-3">
        <FanvueAvatar src={proxyImage(me.avatar, accountId, null, thumbWidth(64), "cover")} name={me.name ?? me.username ?? ""}
          className="size-16 border-4 border-bg-elev-1 text-[16px]" />
        <InventoryLink pattern="/myprofile/edit" className="text-[13px] text-accent hover:text-accent-hover">Edit profile</InventoryLink>
      </div>
      <div className="mt-3 flex min-w-0 flex-wrap items-center gap-2">
        <h2 className="min-w-0 truncate text-[18px] font-semibold text-fg">{me.name || DASH}</h2>
        <ControlButton id="/{username}#verified" aria-label="Verified badge" className="h-6 px-2 text-[12px]">Verified</ControlButton>
      </div>
      <p className="truncate text-[14px] text-fg-dim">{handle(me)}</p>
      {me.about && <p className="mt-3 whitespace-pre-line break-words text-[14px] text-fg">{me.about}</p>}
      <dl className="mt-4 flex flex-wrap gap-x-8 gap-y-2 text-[14px]">
        <Stat label="Subscribers">{me.subscribersCount ?? DASH}</Stat>
        <Stat label="Subscription price">{price(me)}</Stat>
      </dl>
    </>
  );
}

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col">
      <dt className="text-[12px] text-fg-dim">{label}</dt>
      <dd className="font-medium text-fg">{children}</dd>
    </div>
  );
}

function ContentTabs() {
  return (
    <IfCard className="max-w-3xl">
      <div role="tablist" aria-label="Profile content" className="flex gap-4 border-b border-border">
        <GreyedTab id="/{username}#posts">Posts</GreyedTab>
        <GreyedTab id="/{username}#media">Media</GreyedTab>
      </div>
      <p className="py-6 text-center text-[14px] text-fg-dim">Posts and media aren&apos;t wired yet.</p>
    </IfCard>
  );
}

function GreyedTab({ id, children }: { id: ControlId; children: ReactNode }) {
  const c = useManagerControl(id);
  if (!c) return null;
  return (
    <span className="relative inline-flex">
      <button type="button" role="tab" aria-selected={false}
        className="-mb-px border-b-2 border-transparent px-1 pb-2 text-[14px] text-fg-dim aria-disabled:cursor-not-allowed" {...c.props}>
        {children}
      </button>
      {c.note}
    </span>
  );
}

function DropsCard() {
  const c = useManagerControl("/{username}#drops");
  if (!c) return null;
  return (
    <div className="relative max-w-3xl">
      <button type="button" aria-label="Drops"
        className="w-full rounded-[12px] border border-dashed border-border bg-bg-elev-1 px-6 py-5 text-left aria-disabled:cursor-not-allowed" {...c.props}>
        <span className="block text-[16px] font-medium text-fg">Drops</span>
        <span className="mt-1 block break-words text-[13px] text-fg-dim">{c.text}</span>
      </button>
      {c.note}
    </div>
  );
}

const PROFILE_FIELDS: readonly Field[] = [
  { label: "Display name", value: displayName },
  { label: "Handle", value: handle },
  { label: "Avatar", value: avatar },
  { label: "About", value: (me) => <span className="whitespace-pre-line">{me.about || DASH}</span> },
];

export function FanvueProfileInfo() {
  return (
    <MeFields title="Profile info" failed="Couldn't load the profile." fields={PROFILE_FIELDS} save="/myprofile/edit/profile-info#save"
      lacking={[["/myprofile/edit/profile-info#location", "Location"], ["/myprofile/edit/profile-info#website", "Website"]]} />
  );
}

const ACCOUNT_FIELDS: readonly Field[] = [
  { label: "Display name", value: displayName },
  { label: "Handle", value: handle },
  { label: "Account type", value: (me) => (me.isPerformer == null ? DASH : me.isPerformer ? "Creator" : "Fan") },
  { label: "Subscription price", value: price },
];

export function FanvueAccountInfo() {
  return (
    <MeFields title="Account info" failed="Couldn't load the account." fields={ACCOUNT_FIELDS} save="/settings/account/info#save"
      lacking={[
        ["/settings/account/info#online-status", "Online status", "toggle"],
        ["/settings/account/info#tips", "Tips", "toggle"],
        ["/settings/account/info#earning", "Earning", "toggle"],
      ]} />
  );
}
