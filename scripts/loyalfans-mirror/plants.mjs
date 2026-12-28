import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { CLEAN_FONTS, FONT_PLANTS } from "./font-plants.mjs";
import { guard } from "./guard.mjs";
import { entries } from "./tree.mjs";
import { BOOT_TEXT } from "./wire.mjs";

const BUILD = "a0b1c2d3e4f5";
const S = `static/${BUILD}`;
const SUPPLIED = { names: ["Planted Person", "Zo Qu"], ids: ["48213", "plantedUID"] };
const HOSTS = ["www.google-analytics.com", "analytics.google.com", "www.googletagmanager.com", "fcmregistrations.googleapis.com", "fonts.gstatic.com", "pagead2.googlesyndication.com", "stream-log.dditscdn.com", "planted.s3.amazonaws.com", "planted.zendesk.com", "static.hotjar.com", "planted.polotno.com", "api.rollbar.com", "api.lovense-api.com", "influencery.com"];

const TEXTS = [
  ["loyalfans-host", "text", "www.loyalfans.com"],
  ...HOSTS.map((h) => ["third-party-host", h.split(".").at(-2), h]),
  ["loyalfans-host", "percent", "www%2eloyalfans%2ecom"],
  ["handle", "percent-broken", "%ff%40someone"],
  ["handle", "percent-twice", "%2540someone"],
  ["handle", "entity", "&amp;#64;someone"],
  ["handle", "js-u", "\\u0040someone"],
  ["handle", "js-u-braces", "\\u{40}someone"],
  ["handle", "js-x", "\\x40someone"],
  ["credential", "js-newline", "x\\nJBSWY3DPEHPK3PXP"],
  ["handle", "css-escape", "\\40 someone"],
  ["remote", "json-slashes", "https\\:\\/\\/planted"],
  ["handle", "full-width", "\uff20someone"],
  ["handle", "zero-width", "@\u200bsomeone"],
  ["handle", "annotation", "@\ufff9someone"],
  ["loyalfans-host", "soft-hyphen", "loyal\u00adfans.com"],
  ["encoding", "unsettled", `%${"25".repeat(12)}40x`],
  ["remote", "https", "https:example"],
  ["remote", "scheme", "ftp://example.org/x"],
  ["remote", "slashes", "see //example.org/x"],
  ["remote", "mailto", "mailto:x"],
  ["handler", "javascript-text", "java\nscript:void(0)"],
  ["data-uri", "text", "data:;base64,AAAA"],
  ["data-uri", "parameters", "data:text/plain;charset=utf-8,x"],
  ["data-uri", "whitespace", "data : text/plain ; x"],
  ["email", "text", "leak@example.com"],
  ["email", "split", "leak@<b>example.com</b>"],
  ["email", "wbr", "leak@<wbr>example.com"],
  ["email", "style-inside", "leak@<style></style>example.com"],
  ["ipv4", "text", "192.0.2.1"],
  ["ipv6", "text", "2001:db8::1:2"],
  ["digit-run", "text", "900000000001"],
  ["digit-run", "dotted", "user.900000000001"],
  ["digit-run", "split", "900000<i>000001</i>"],
  ["digit-run", "phone-plus", "+44 20 7946 0958"],
  ["digit-run", "phone", "(415) 555-0132"],
  ["digit-run", "phone-bare", "415-555-0132"],
  ["digit-run", "phone-glued", "(415)555-0132"],
  ["digit-run", "phone-spaced", "415     555     0132"],
  ["uuid", "text", "6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5"],
  ["handle", "text", "@someone"],
  ["handle", "placeholder-longer", "@fan8675309"],
  ["handle", "placeholder-dash", "@yourmodel-planted"],
  ["handle", "placeholder-dot", "@yourmodel.planted"],
  ["handle", "placeholder-before", "thanks.@yourmodel"],
  ["handle", "placeholder-split", "@yourmodel<b>planted</b>"],
  ["handle", "placeholder-capital", "<span>@fan1</span><b>Smith</b>"],
  ["handle", "dotted", "thanks.@planted_m"],
  ["amount", "text", "$987.65"],
  ["amount", "placeholder-like", "$1.00"],
  ["amount", "placeholder-longer", "$0.004"],
  ["amount", "code", "USD 987.65"],
  ["amount", "code-lower", "usd 987.65"],
  ["amount", "code-glued", "balanceUSD: 987.65"],
  ["amount", "code-minus", "USD -987.65"],
  ["amount", "suffix", "1.987,65 €"],
  ["amount", "code-suffix", "987.65 usd"],
  ["amount", "code-spaced", "987.65    USD"],
  ["amount", "cents", "$.97"],
  ["amount", "minus", "$-987.65"],
  ["amount", "parens", "$(987.65)"],
  ["credential", "jwt", "eyJab.cd"],
  ["credential", "bearer", "Bearer synthetic"],
  ["credential", "hex", "abcdefabcdefabcd<b>efabcdefabcdefab</b>"],
  ["credential", "hex-prefix", "msg-abcdefabcdefabcdefabcdefabcdefab"],
  ["credential", "cookie", "NEXOSESSION"],
  ["credential", "field", "token=synthetic"],
  ["credential", "field-json", '{"api key" : "synthetic"}'],
  ["credential", "base64", "ab/Synthetic+Planted/Synthetic+Planted/Synthetic"],
  ["credential", "lower", "synthetic0session1value2xyz"],
  ["credential", "mixed", "Synthetic-Session_Value-0xyz"],
  ["credential", "uid", "conversation-ab3x-synthetic-9planted-qwerty-7u"],
  ["credential", "uid-kebab", "yksrlqzvht9-aswdzfqkxpi1-rhmgepxkwj-zvjxyqw"],
  ["credential", "uid-letters", "msg_abcdefghijklmnopqrstuvwxyzabcdefghijklmnopq"],
  ["credential", "uid-split", "ab3xsynthetic<b>9PlantedQwerty</b>uiopasdfgh9jklzxcvb"],
  ["credential", "secret", "JBSWYSDPEHPKSPXP"],
  ["credential", "secret-lower", "jbswy3dpehpk3pxp"],
  ["credential", "secret-groups", "JBSW YSDP EHPK SPXP"],
  ["credential", "secret-groups-lower", "jbsw y3dp ehpk 3pxp"],
  ["credential", "secret-groups-eight", "JBSWY3DP EHPK3PXP"],
  ["credential", "secret-groups-eight-lower", "jbswy3dp-ehpk3pxp"],
  ["credential", "secret-groups-three", "JBS WY3 DPE HPK 3PX P"],
  ["credential", "secret-groups-ten", "KEYS JBSWY3DPEH PK3PXP"],
  ["credential", "secret-groups-split", "<b>JBSW</b><b>YSDP</b><b>EHPK</b><b>SPXP</b>"],
  ["upload-key", "field", "adt.sk"],
  ["upload-key", "json", '{"adt": {  "x": 1, "sk" }}'],
  ["upload-key", "pair", "pk: synthetic"],
  ["upload-key", "aws", "AKIA" + "SYNTHETICPLANTED"],
  ["upload-key", "signed", "X-Amz-Signature"],
  ["identity", "split", "PLANTED <b>Person</b>"],
  ["identity", "split-short", "<span>Zo</span><span>Qu</span>"],
  ["identity", "custom-element", "Planted <lf-highlight>Person</lf-highlight>"],
  ["identity", "accent", "Pl\u00e1nted Person"],
  ["identity", "glued", "plantedperson"],
  ["identity", "short", "zo-qu"],
  ["supplied-id", "digits", "chat-48213"],
  ["supplied-id", "opaque", "u_PlantedUid"],
].map(([kind, variant, html]) => [kind, variant, `<p>${html}</p>`]);

const ELEMENTS = [
  ["loyalfans-host", "attribute-name", '<p www.loyalfans.com=""></p>'],
  ["loyalfans-host", "element-name", "<x-loyalfans.com></x-loyalfans.com>"],
  ["identity", "element-name", "<plantedperson></plantedperson>"],
  ["identity", "class", '<p class="chat-planted-person-x">x</p>'],
  ["identity", "angular-name", '<p _ngcontent-plantedperson-c12="">x</p>'],
  ["credential", "attribute", '<p id="abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrs">x</p>'],
  ["handle", "attribute", '<p class="@someone">x</p>'],
  ["handle", "attribute-percent", '<p title="%40someone">x</p>'],
  ["amount", "attribute", '<p class="$987.65">x</p>'],
  ["credential", "button-name", '<button name="token" value="synthetic">x</button>'],
  ["form-value", "no-type", '<input value="x">'],
  ["form-value", "hidden", '<input type="hidden" name="sk" value="synthetic">'],
  ["form-value", "one-time-code", '<input type="text" autocomplete="one-time-code" value="831265">'],
  ["form-value", "number", '$<input type="number" value="428.33">'],
  ["form-value", "type-unknown", '<input type="planted" value="x">'],
  ["form-value", "beside-placeholder", '<input type="text" value="@fan1 x">'],
  ["form-value", "textarea", "<textarea>x</textarea>"],
  ["remote", "href", '<a href="x-planted:y">x</a>'],
  ["sink", "href", '<a href="/elsewhere">x</a>'],
  ["sink", "fragment", '<a href="#planted">x</a>'],
  ["sink", "src", '<img src="/elsewhere.png" alt="">'],
  ["sink", "srcset", '<img srcset="/elsewhere.png 2x" alt="">'],
  ["sink", "style", '<p style="background:url(/elsewhere.png)">x</p>'],
  ["sink", "fill", '<svg><rect fill="url(/elsewhere.png)"></rect></svg>'],
  ["handle", "fill", '<svg><rect fill="\\40 someone"></rect></svg>'],
  ["sink", "smil", '<svg><animate attributeName="fill" values="url(/elsewhere.png)"></animate></svg>'],
  ["sink", "xlink", '<svg><use xlink:href="/elsewhere"></use></svg>'],
  ["digit-run", "geometry", '<svg><path d="M900000000001 0"></path></svg>'],
  ["supplied-id", "geometry", '<svg viewBox="0 0 48213 9"></svg>'],
  ["form-action", "action", '<form action="/elsewhere"></form>'],
  ["form-action", "formaction", '<button formaction="/elsewhere">x</button>'],
  ["data-uri", "src", '<img src="data:image/png;base64,AAAA" alt="">'],
  ["handler", "on", '<p onclick="x">x</p>'],
  ["handler", "href", '<a href="javascript:void(0)">x</a>'],
  ["handler", "srcdoc", '<p srcdoc="x">x</p>'],
  ["script", "html", "<script></script>"],
  ["dead-node", "animate", '<svg><animate attributeName="href"></animate></svg>'],
  ["dead-node", "animate-transform", '<svg><animateTransform attributeName="href"></animateTransform></svg>'],
  ["dead-node", "element", "<object></object>"],
  ["ng-reflect", "attribute", '<div ng-reflect-x="y"></div>'],
  ["comment", "html", "<!-- c -->"],
  ["attribute", "unknown", '<div foo="y"></div>'],
  ["attribute", "data", '<div data-planted="y"></div>'],
  ["attribute", "quote", "<div title='z'></div>"],
  ["attribute", "end-tag", '<p>x</p title="z">'],
  ["attribute", "target", '<a href="#" target="_blank">x</a>'],
  ["attribute", "xmlns", '<svg xmlns="x"></svg>'],
  ["attribute", "xmlns-xlink", '<svg xmlns:xlink="x"></svg>'],
];

const CLEAN_BODY = [
  "<p>@yourmodel</p><p>Hi @fan1, you have $0.00 ($0)</p><p>Email: model@example.com</p>",
  "<p>Balance:<b>$0.00</b>Withdraw</p><p>4.8 of 5, 12:30, 100%, 2024-05-01</p>",
  "<div>12345<div>67890</div>12345</div>",
  "<div><a>Home</a><b>12</b><a>Messages</a><b>3</b><a>Notifications</a><a>Subscribers</a></div>",
  '<p class="mat-form-field-appearance-outline-with-label">x</p><p class="mat-mdc-form-field-type-mat-input-2 mdc-notched-outline--upgraded" _ngcontent-ng-c1234567890="">x</p>',
  '<svg viewBox="0 0 24 24"><path d="M19.123456-3H5c-1-1H9a-3-3L2-7v14h18"></path><circle cx="0.1234567890123" fill="none"></circle></svg>',
  '<input type="text" name="email" value=""><input type="password" name="password" autocomplete="current-password">',
  '<input type="email" value="model@example.com"><input type="hidden" value="$0.00"><textarea>@yourmodel</textarea><textarea></textarea>',
  '<input type="checkbox" value="on"><input type="Radio" value="all"><input type="button" value="Save"><input type="submit" value="Send"><input type="reset" value="Clear"><select><option value="newest">Newest</option></select>',
  "<h2>ACCOUNT SETTINGS SECURITY</h2><h2>SETTINGS SECURITY</h2><h2>WINDOWS7 TIPS</h2><p>can use mp4 and mov too</p>",
];

const page = (body, head = "") => `<!DOCTYPE html><html><head><meta charset="utf-8"><title>t</title>${head}</head><body>${body}</body></html>`;
const X = page("<p>x</p>");
const PAGES = [
  ["comment", "css", page("<p>x</p>", "<style>/* c */</style>")],
  ["script", "second-boot", page("<p>x</p>", `<script>${BOOT_TEXT}</script>`.repeat(2))],
  ["dead-node", "link", page("<p>x</p>", '<link rel="preload" href="#">')],
  ["dead-node", "meta", page("<p>x</p>", '<meta name="planted" content="x">')],
  ["dead-node", "stray", page("<p>x</p></span>")],
  ["dead-node", "doctype", X.replace("html>", 'html PUBLIC "leak@example.com">')],
  ["dead-node", "doctype-case", X.replace("DOCTYPE", "doctype")],
  ["entity", "text", page("<p>&period;</p>")],
  ["encoding", "charset", X.replace("utf-8", "latin1")],
  ["encoding", "bom", `\ufeff${X}`],
  ["encoding", "control", page("<p>\u0001</p>")],
  ["encoding", "noncharacter", page("<p>\uffff</p>")],
  ["encoding", "bytes", Buffer.concat([Buffer.from(X), Buffer.from([0xff])])],
].map(([kind, variant, body]) => [kind, variant, `pages/${kind}-${variant}.html`, body]);

const CSS_FILE = `${S}/lines.css`;
const CSS = [
  ["remote", "css", ".a{background:url(//example.org/a.png)}"],
  ["remote", "css-slashes", ".a{color:a//planted}"],
  ["remote", "css-selector", '[title="x-planted:y"]{color:red}'],
  ["remote", "css-value", ".a{color:x-planted:y}"],
  ["sink", "css", ".a{background:url(/elsewhere.png)}"],
  ["sink", "css-escape", `.a{background:url(/loyalfans-mirror/${CSS_FILE}\\78)}`],
  ["sink", "css-string", '.a{background:image-set("elsewhere.png" 1x)}'],
  ["sink", "css-import", '@import "x.css";'],
  ["sink", "css-import-quoted", '.a{font-family:"@import"}'],
  ["data-uri", "css-escape", ".a{background:url(\\64 ata:x)}"],
  ["data-uri", "css-string-escape", '.a{background:image-set("\\64 ata:x")}'],
  ["loyalfans-host", "css", ".www\\.loyalfans\\.com{color:red}"],
  ["email", "css", '.a{font-family:"leak@example.com"}'],
  ["handle", "css", '.a{font-family:"@someone"}'],
  ["handle", "css-ident", ".a{color:\\@someone}"],
  ["handle", "css-at", "@someone{color:red}"],
  ["amount", "css", '.a{font-family:"$987.65"}'],
  ["amount", "css-tokens", ".a{color:$/**/987}"],
  ["credential", "css-string", '.a{font-family:"token:synthetic"}'],
  ["credential", "css-variable", ".a{--token:synthetic}"],
  ["identity", "css-angular", "._ngcontent-plantedperson-c12{color:red}"],
  ["css-content", "content", '.a::after{content:"abc"}'],
  ["css-content", "content-escape", '.a::after{content:"\\62"}'],
  ["css-content", "quotes", '.a{quotes:"a" "b"}'],
  ["css-content", "attr", ".a::after{content:attr(title)}"],
  ["css-content", "variable", ".a::after{content:var(--x)}"],
  ["css-content", "name-escape", '.a::after{c\\6f ntent:"abc"}'],
  ["css-content", "name-letter-escape", '.a::after{con\\tent:"abc"}'],
  ["comment", "stylesheet", ".a{color:red}/* c */"],
  ["encoding", "css-charset", '@charset "latin1";'],
];
const CLEAN_CSS = [
  '@charset "utf-8";',
  '@font-face{font-family:"Rubik";unicode-range:U+0301-0304,U+0000-00FF;src:local("Rubik") format("woff2")}',
  '.a::before{content:""}.b{z-index:2147483647}.w-1\\/2{width:33.33333333333333%}[class$="x"]{--gap:0.123456789012px}',
  "@media (min-width:600px){.mat-form-field-appearance-outline-with-label:hover{color:#abcdef}}",
  ".a[_ngcontent-ng-c1234567890]{margin:-.5px}",
];
const SVG = '<svg xmlns="http://www.w3.org/2000/svg"';
const FILES = [
  ...FONT_PLANTS.map(([kind, variant, ext, body]) => [kind, variant, `${S}/${variant}.${ext}`, body]),
  ["file-type", "binary", `${S}/x.bin`, Buffer.alloc(4)],
  ["sink", "css-unclosed", `${S}/b1.css`, ".a{color:red"],
  ["sink", "css-overclosed", `${S}/b2.css`, ".a{color:red}}"],
  ["sink", "css-unclosed-comment", `${S}/b3.css`, ".a{color:red}/* c"],
  ["sink", "css-unclosed-string", `${S}/b4.css`, '.a{color:red}[title="c\n]{color:red}'],
  ["sink", "css-bad-url", `${S}/b5.css`, "@media url(a b){}"],
  ["sink", "css-stray-escape", `${S}/b6.css`, ".a{color:red}\\\n.b{color:red}"],
  ["sink", "css-unclosed-paren", `${S}/b7.css`, ".a{color:red}("],
  ["sink", "css-order", `${S}/b8.css`, "}.a{color:red"],
  ["sink", "css-paren-order", `${S}/b9.css`, ".a{color:x)(}"],
  ["css-content", "css-line-end-escape", `${S}/crlf.css`, '.a{c\\6f\r\nntent:"abc"}'],
  ["attribute", "broken-svg", `${S}/b.svg`, "<svg"],
  ["dead-node", "svg-instruction", `${S}/p.svg`, `${SVG}><?x y?></svg>`],
  ["entity", "svg-doctype", `${S}/d.svg`, `<!DOCTYPE svg>${SVG}/>`],
  ["encoding", "svg", `${S}/c.svg`, `<?xml version="1.0" encoding="latin1"?>${SVG}/>`],
  ["email", "svg", `${S}/r.svg`, '<a xmlns="http://www.w3.org/2000/svg">leak@<tspan>example.com</tspan></a>'],
  ["script", "svg", `${S}/i.svg`, `${SVG}><script/></svg>`],
  ["digit-run", "path", `${S}/icon.900000000001.css`, ".a{color:red}"],
  ["credential", "path", `${S}/abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrs.css`, ".a{color:red}"],
  ["loyalfans-host", "path", `${S}/app.loyalfans.com/a.css`, ".a{color:red}"],
  ["path-name", "path", `${S}/a~b.css`, ".a{color:red}"],
];
const LINK = `${S}/link.css`;
const TABLE = "pages table";
const TABLE_ROWS = [
  ["sink", "table-label", '  "home": "/messages",'],
  ["email", "table-label", '  "home/x": "leak@example.com",'],
  ["handle", "table-escape", '  "home/y": "\\u0040someone",'],
  ["handle", "table-double-escape", '  "home/z": "\\\\u0040someone",'],
  ["loyalfans-host", "table-key", '  "www.loyalfans.com": "x",'],
  ["handle", "table-line", "// @someone"],
];
const CLEAN_ROWS = ['  "home": "Home",', '  "settings/account/security/password": "Password",', '  "messages": "/loyalfans-manager/home",'];

const SHAPE = /^(?:entry \d+|pages table): [a-z\d-]+ at (?:file|path|doctype|(?:line|name record|table) \d+|(?:\/(?:[a-zA-Z\d]+|\*)(?:\[\d+\])?)+)$/;
const BODY_PAGE = "pages/body.html";
const CLEAN_FILES = [
  ["pages/clean.html", page(CLEAN_BODY.join(""), "<style>.a{color:red}</style>")],
  [`${S}/clean.css`, `${CLEAN_CSS.join("\n")}\n.c{font-family:"Rub\\\nik"}`],
  [`${S}/clean.svg`, `${SVG}><defs><path id="i" d="M0 0h1"/></defs><use href="#i"/></svg>`],
  ...CLEAN_FONTS.map(([ext, body]) => [`${S}/clean.${ext}`, body]),
];

export function selfTest(fail) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "loyalfans-selftest-"));
  try {
    const write = (rel, body) => {
      fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
      fs.writeFileSync(path.join(root, rel), body);
    };
    const body = [...TEXTS, ...ELEMENTS];
    write(BODY_PAGE, page(body.map(([, , html]) => `<div>${html}</div>`).join("")));
    write(CSS_FILE, CSS.map(([, , line]) => line).join("\n"));
    for (const [, , rel, data] of [...PAGES, ...FILES]) write(rel, data);
    for (const [rel, data] of CLEAN_FILES) write(rel, data);
    fs.symlinkSync("absent", path.join(root, LINK));
    const where = new Map(entries(root).map((e) => [e.rel, e.where]));
    const lib = { where: TABLE, text: [...TABLE_ROWS.map(([, , row]) => row), ...CLEAN_ROWS].join("\n") };
    const leaks = guard(root, BUILD, [lib], Buffer.alloc(0), SUPPLIED);
    const expected = [
      ...body.map(([kind, variant], i) => [kind, variant, where.get(BODY_PAGE), `/html/body/div${i ? `[${i + 1}]` : ""}`]),
      ...CSS.map(([kind, variant], i) => [kind, variant, where.get(CSS_FILE), `line ${i + 1}`]),
      ...[...PAGES, ...FILES].map(([kind, variant, rel]) => [kind, variant, where.get(rel), ""]),
      ["special-file", "symlink", where.get(LINK), ""],
      ...TABLE_ROWS.map(([kind, variant], i) => [kind, variant, TABLE, `line ${i + 1}`]),
    ];
    const missed = expected.filter(([kind, , file, at]) => {
      const start = `${file}: ${kind} at ${at}`;
      return !leaks.some((l) => l === start || l.startsWith(at ? `${start}/` : start));
    });
    if (missed.length) fail(`self-test: the leak guard missed ${missed.map(([kind, variant]) => `${kind} (${variant})`).join(", ")} on the planted tree`);
    const clean = new Set(CLEAN_FILES.map(([rel]) => where.get(rel)));
    const refused = leaks.filter((l) => clean.has(l.split(": ")[0]) || Number(l.match(/^pages table: .* line (\d+)$/)?.[1]) > TABLE_ROWS.length);
    if (refused.length) fail(`self-test: the leak guard refused a clean plant: ${refused.join(", ")}`);
    if (leaks.some((l) => !SHAPE.test(l) || /planted/i.test(l))) fail("self-test: a leak line carries more than an entry, a kind and a location");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
}
