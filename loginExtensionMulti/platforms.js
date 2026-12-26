const AMPLIFY = "CognitoIdentityServiceProvider";
const AMPLIFY_FIELDS = {
  accessToken: "access_token",
  idToken: "id_token",
  refreshToken: "refresh_token",
  deviceKey: "device_key",
  deviceGroupKey: "device_group_key",
  clockDrift: "clock_drift",
};

function notSignedIn(p) {
  return new Error(`Sign in to ${p.label} in the open tab first, then copy again`);
}

function cookieValue(cookies, name) {
  return cookies.find((c) => c.name === name && c.value)?.value || null;
}

function parseIds(text) {
  try {
    return JSON.parse(String(text || "").replace(/([:[,]\s*)(-?\d{16,})(?=\s*[,}\]])/g, '$1"$2"'));
  } catch (_) {
    return null;
  }
}

function idText(v) {
  return (typeof v === "string" && v) || typeof v === "number" ? String(v) : null;
}

function storedString(raw) {
  const v = parseIds(raw);
  return typeof v === "string" ? v : raw || null;
}

function jwtClaim(token, claim) {
  try {
    const seg = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return idText(JSON.parse(atob(seg + "=".repeat((4 - (seg.length % 4)) % 4)))[claim]);
  } catch (_) {
    return null;
  }
}

function acceptLanguage(languages) {
  return (languages || [])
    .slice(0, 5)
    .map((l, i) => (i ? `${l};q=${(1 - i / 10).toFixed(1)}` : l))
    .join(",") || "en-US,en;q=0.9";
}

function amplifyTokens(cookies) {
  const last = cookies.find((c) => c.name.startsWith(`${AMPLIFY}.`) && c.name.endsWith(".LastAuthUser"));
  if (!last) return null;
  const clientId = last.name.split(".")[1];
  const username = decodeURIComponent(last.value);
  const prefix = `${AMPLIFY}.${clientId}.`;
  const out = { client_id: clientId, username };
  for (const c of cookies) {
    if (!c.name.startsWith(prefix)) continue;
    const rest = c.name.slice(prefix.length);
    const dot = rest.lastIndexOf(".");
    const field = AMPLIFY_FIELDS[rest.slice(dot + 1)];
    if (field && decodeURIComponent(rest.slice(0, dot)) === username) out[field] = decodeURIComponent(c.value);
  }
  return out.access_token && out.id_token && out.refresh_token ? out : null;
}

const withStorage = (page) => ({ local_storage: page.local, session_storage: page.session });

// `unchecked`: nobody has seen this site's signed-in state yet, so the copy cannot tell a login from a guest.
// Origins are `*://`: with `https://` alone Chrome hides every cookie the site set without the Secure flag.
const EXTRA_PLATFORMS = [
  {
    key: "mym",
    label: "MYM",
    url: "https://creators.mym.fans/",
    origins: ["*://creators.mym.fans/*"],
    cookieDomain: "creators.mym.fans",
    probe: (cookies) => {
      const tokens = amplifyTokens(cookies);
      return tokens && { url: "https://api.mym.fans/creators/me", bearer: tokens.access_token };
    },
    read(cookies, page) {
      const cognito = amplifyTokens(cookies);
      if (!cognito) throw notSignedIn(this);
      const accountId = idText(parseIds(page.probe)?.id);
      if (!accountId) throw new Error("MYM did not say which creator this is. Reload the MYM tab and copy again");
      return { accountId, cognito, cookies: cookies.filter((c) => !c.name.startsWith(`${AMPLIFY}.`)) };
    },
  },
  {
    key: "justforfans",
    label: "JustFor.Fans",
    url: "https://justfor.fans/login",
    origins: ["*://justfor.fans/*"],
    cookieDomain: "justfor.fans",
    read(cookies) {
      const accountId = cookieValue(cookies, "jffUserID");
      if (!accountId || accountId === "0") throw notSignedIn(this);
      return { accountId, cookies };
    },
  },
  {
    key: "loyalfans",
    label: "LoyalFans",
    url: "https://www.loyalfans.com/login",
    origins: ["*://www.loyalfans.com/*", "*://loyalfans.com/*"],
    cookieDomain: "loyalfans.com",
    unchecked: true,
    read(cookies) {
      const token = cookieValue(cookies, "NEXOSESSION");
      if (!token) throw notSignedIn(this);
      return { accountId: null, token, cookies };
    },
  },
  {
    key: "manyvids",
    label: "ManyVids",
    url: "https://www.manyvids.com/Login",
    origins: ["*://www.manyvids.com/*", "*://manyvids.com/*", "*://api.manyvids.com/*"],
    cookieDomain: "manyvids.com",
    probe: () => ({ url: "https://api.manyvids.com/auth/viewer/v1" }),
    read(cookies, page) {
      const accountId = idText(parseIds(page.probe)?.user?.userId);
      if (!accountId) throw notSignedIn(this);
      return { accountId, cookies };
    },
  },
  {
    key: "passes",
    label: "Passes",
    url: "https://www.passes.com/login",
    origins: ["https://www.passes.com/*"],
    storage: { local: "^(access-token|refresh-token)$|device" },
    read(_cookies, page) {
      const token = storedString(page.local["access-token"]);
      if (!token) throw notSignedIn(this);
      return {
        accountId: jwtClaim(token, "sub"),
        access_token: token,
        refresh_token: storedString(page.local["refresh-token"]),
        device: Object.fromEntries(Object.entries(page.local).filter(([k]) => /device/i.test(k))),
      };
    },
  },
  {
    key: "subs",
    label: "Subs",
    url: "https://subs.com/auth/signin",
    origins: ["*://subs.com/*"],
    cookieDomain: "subs.com",
    probe: () => ({ url: "https://subs.com/api/auth/session" }),
    read(cookies, page) {
      const user = parseIds(page.probe)?.user;
      if (!user) throw notSignedIn(this);
      return { accountId: idText(user.id), cookies };
    },
  },
  {
    key: "fanfix",
    label: "Fanfix",
    url: "https://app.fanfix.io/login",
    origins: ["*://app.fanfix.io/*", "*://creator.fanfix.io/*", "*://fanfix.io/*"],
    cookieDomain: "fanfix.io",
    storage: { local: ".*", session: ".*" },
    unchecked: true,
    read: (cookies, page) => ({ accountId: null, cookies, ...withStorage(page) }),
  },
  {
    key: "fancentro",
    label: "FanCentro",
    url: "https://fancentro.com/login",
    origins: ["*://fancentro.com/*"],
    cookieDomain: "fancentro.com",
    storage: { local: ".*", session: ".*" },
    unchecked: true,
    read: (cookies, page) => ({ accountId: null, cookies, ...withStorage(page) }),
  },
];

function buildSession(p, cookies, page) {
  const { accountId, ...credential } = p.read(cookies, page);
  return {
    platform: p.key,
    accountId,
    user_agent: page.userAgent,
    accept_language: acceptLanguage(page.languages),
    ...credential,
  };
}

function plainCookie(c) {
  return {
    name: c.name,
    value: c.value,
    domain: c.domain,
    path: c.path,
    secure: c.secure,
    httpOnly: c.httpOnly,
    sameSite: c.sameSite,
    ...(c.expirationDate ? { expires: c.expirationDate } : {}),
  };
}

async function readPage(probe, storage) {
  let answer = null;
  if (probe) {
    try {
      const r = await fetch(probe.url, {
        signal: AbortSignal.timeout(8000),
        ...(probe.bearer
          ? { headers: { Authorization: `Bearer ${probe.bearer}` }, credentials: "omit" }
          : { credentials: "include" }),
      });
      if (r.ok) answer = await r.text();
    } catch (_) {}
  }
  const pick = (area, keys) =>
    keys ? Object.fromEntries(Object.entries(area).filter(([k]) => new RegExp(keys, "i").test(k))) : {};
  return {
    probe: answer,
    userAgent: navigator.userAgent,
    languages: [...navigator.languages],
    local: pick(localStorage, storage.local),
    session: pick(sessionStorage, storage.session),
  };
}

async function openTabOf(p) {
  const tabs = await chrome.tabs.query({ url: p.origins });
  return tabs.sort((a, b) => b.active - a.active || (b.lastAccessed || 0) - (a.lastAccessed || 0))[0] || null;
}

async function copyExtra(p) {
  if (!(await chrome.permissions.request({ origins: p.origins }))) {
    throw new Error(`Chrome was not allowed to read ${p.label}`);
  }
  const tab = await openTabOf(p);
  if (!tab) {
    await chrome.tabs.create({ url: p.url });
    return showToast(`${p.label} opened. Sign in, then copy`);
  }
  const cookies = p.cookieDomain
    ? (await chrome.cookies.getAll({ domain: p.cookieDomain })).map(plainCookie)
    : [];
  const [{ result: page }] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: readPage,
    args: [p.probe?.(cookies) || null, p.storage || {}],
  });
  await copyToClipboard(
    JSON.stringify(buildSession(p, cookies, page), null, 2),
    p.unchecked ? `${p.label} copied. Only works if that tab was signed in` : `${p.label} session copied`
  );
}

function initExtras() {
  const list = $("extra-list");
  for (const p of EXTRA_PLATFORMS) {
    const row = document.createElement("div");
    row.className = "acct-row";
    row.innerHTML =
      `<div class="id"><span class="handle">${escapeHtml(p.label)}</span>` +
      (p.unchecked && p.storage ? `<span class="sub-id" style="white-space:normal">Copies everything this site stored in Chrome: all its cookies and page data</span>` : "") +
      `</div>` +
      `<button data-key="${p.key}">Copy session</button>`;
    list.appendChild(row);
  }
  list.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-key]");
    if (!btn) return;
    btn.disabled = true;
    try {
      await copyExtra(EXTRA_PLATFORMS.find((p) => p.key === btn.dataset.key));
    } catch (err) {
      showToast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });
}
