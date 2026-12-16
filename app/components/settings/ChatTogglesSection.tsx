"use client";

import { CREATOR_SORT_LABEL } from "@/components/chat/creatorSort";
import { useCreatorSort, type CreatorSort } from "@/components/chat/useCreatorTabs";
import { SURFACE_LABELS } from "@/components/MoneyRailSettings";
import { Field, FieldSelect, Section, ToggleRow } from "@/components/settings/SettingsPanel";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { useRailSettings } from "@/hooks/useRailSettings";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { SURFACE_VALUES, railVisibleOn, withRailOn } from "@/lib/moneyRailStorage";
import { NOTIF_TYPES, PRO_KEYS } from "@/lib/notifSettings";

const SORT_OPTIONS = (Object.keys(CREATOR_SORT_LABEL) as CreatorSort[]).map((value) => ({ value, label: CREATOR_SORT_LABEL[value] }));
const PRO_LABEL = new Map(NOTIF_TYPES.map((t) => [t.key, t.label]));

export default function ChatTogglesSection() {
  const { sort, setSort, ready } = useCreatorSort();
  const rail = useRailSettings();
  const { settings, setPro } = useNotificationSettings();
  if (!chatTogglesInSettings()) return null;
  return (
    <Section title="Messages Pro (this browser, saves instantly)">
      <Field label="Order models" htmlFor="pref-order-models">
        <FieldSelect id="pref-order-models" value={sort} options={SORT_OPTIONS} onChange={setSort} disabled={!ready} />
      </Field>
      <Field label="Buys & tips box (BoxNotif) shows on">
        {SURFACE_VALUES.map((s) => (
          <ToggleRow
            key={s}
            title={SURFACE_LABELS[s]}
            checked={rail.settings === null || railVisibleOn(rail.settings, s)}
            onChange={(on) => { if (rail.settings) rail.commit(withRailOn(rail.settings, s, on)); }}
          />
        ))}
      </Field>
      <Field label="PopNotif cards pop for">
        {PRO_KEYS.map((k) => (
          <ToggleRow key={k} title={PRO_LABEL.get(k) ?? k} checked={settings.pro[k]} onChange={(on) => setPro(k, on)} />
        ))}
      </Field>
    </Section>
  );
}
