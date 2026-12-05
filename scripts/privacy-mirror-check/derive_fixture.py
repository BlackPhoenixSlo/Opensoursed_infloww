import hashlib, json, shutil, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
src = REPO / "app/lib/__fixtures__/privacy-mirror/capture"
dst = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else REPO / ".scratch/privacy-mirror-check/fixture-capture"
shutil.rmtree(dst, ignore_errors=True); shutil.copytree(src, dst)
m = json.loads((dst / "manifest.json").read_text())
plan = json.loads((dst / "mirror_plan.json").read_text())

LINKS = '<p class="oi-check-links"><a href="/chat">Abrir mensagens</a> <a href="/myprivacy">Meu Privacy</a></p>'
home = dst / "pages/home.html"
home.write_text(home.read_text().replace('<main class="feed">', '<main class="feed">' + LINKS, 1))

MENU = '<div data-radix-popper-content-wrapper=""><div role="menu" data-state="open" class="dropdown-menu">{items}<button type="button" class="menu-close">Fechar</button></div></div>'
ADDS = [
    ("chat", "chat", "chat/state-filters", '<main class="chat-list">', '<button type="button" class="chat-filter">Filtros</button>', "main.chat-list button.chat-filter", "Todas Não lidas"),
    ("chat/state-thread", "chat", "chat/state-thread-menu", '<main class="chat-thread">', '<button type="button" class="thread-menu" aria-label="Mais opções">Menu</button>', "main.chat-thread button.thread-menu", "Silenciar Arquivar"),
]
for base_id, parent, sid, anchor, opener_html, opener, items in ADDS:
    base = next(e for e in m["entries"] if e["id"] == base_id)
    page = dst / base["file"]
    doc = page.read_text().replace(anchor, anchor + opener_html, 1)
    page.write_text(doc)
    rel = f"pages/{sid}.html"
    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
    menu = MENU.format(items="".join(f'<div role="menuitem" class="menu-item">{w}</div>' for w in items.split(" ", 1)))
    (dst / rel).write_text(doc.replace("</main>", "</main>" + menu, 1))
    name = sid.rsplit("state-", 1)[1]
    m["entries"].append(dict(base, id=sid, kind="state", state=name, file=rel, opener=opener))
    plan.append({"id": sid, "kind": "state", "url": next(p["url"] for p in plan if p["id"] == parent), "parent": parent, "opener": opener, **({"via": base_id} if base_id != parent else {})})

for entry in m["entries"]:
    entry["sha256"] = {"file": hashlib.sha256((dst / entry["file"]).read_bytes()).hexdigest()}
(dst / "manifest.json").write_text(json.dumps(m, indent=1, ensure_ascii=False))
(dst / "mirror_plan.json").write_text(json.dumps(plan, ensure_ascii=False))
print("derived", dst)
