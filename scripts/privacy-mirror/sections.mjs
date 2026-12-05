export const NAV_SECTIONS = ["home", "profile", "chat", "myprivacy", "banco", "vault", "colecoes", "agendado", "creator-hub", "follow", "settings"];

export const SECTION_OF = {
  home: "home",
  topcreators: "home",
  live: "home",
  meeting: "home",
  notes: "home",
  profile: "profile",
  "profile/live": "profile",
  "profile/tips": "profile",
  post: "profile",
  postsarquivados: "profile",
  lixeira: "profile",
  collabs: "profile",
  chat: "chat",
  accountstatus: "chat",
  myprivacy: "myprivacy",
  banco: "banco",
  mywallet: "banco",
  documentos: "banco",
  vault: "vault",
  colecoes: "colecoes",
  agendado: "agendado",
  calendar: "agendado",
  "creator-hub": "creator-hub",
  notificacao: "creator-hub",
  follow: "follow",
  subscriptions: "follow",
  referrals: "settings",
  promotion: "settings",
  settings: "settings",
  "settings/chat-settings": "settings",
  "settings/language": "settings",
  "settings/my-profile": "settings",
  "settings/partners": "settings",
  "settings/personal": "settings",
  "settings/privacy": "settings",
  "settings/refer": "settings",
  "settings/restrictions": "settings",
  "settings/security": "settings",
  "settings/subscription": "settings",
  "settings/theme": "settings",
  becomecreator: "settings",
  "verificacao-identidade": "settings",
  "bug-report": "settings",
  "content-leak-report": "settings",
};

export function placeOf(id) {
  if (!Object.hasOwn(SECTION_OF, id)) return null;
  const section = SECTION_OF[id];
  return { section, sub: id === section ? "" : id.startsWith(`${section}/`) ? id.slice(section.length + 1) : id };
}
