import fcntl, os, shlex, shutil, signal, socket, subprocess, sys, time, urllib.request
from contextlib import contextmanager
from pathlib import Path

HERE=Path(__file__).resolve().parent; REPO=HERE.parents[1]
TREE="app/public/privacy-mirror"
LIBS=("app/lib/privacy-mirror-pages.ts","app/lib/privacy-mirror-build.ts")
KEEP=(*LIBS,"app/tsconfig.json")
SCRATCH=".scratch/privacy-mirror-check"
LOCK=".scratch/mirror-check.lock"
FIXTURE=f"{SCRATCH}/fixture-capture"
DIST=".next/privacy-mock-check"
PORT=int(os.environ.get("PORT","3092"))
WARM=("/privacy-manager/home","/privacy-manager","/privacy-manager/home")
GENERATE=("node","scripts/privacy-mirror.mjs","--capture","{X}","--plan","{X}/mirror_plan.json","--out",TREE,"--lib","app/lib")
CHECKS=("render.py --capture {X} --plan {X}/mirror_plan.json","navigate.py --strict","dark.py","clickall.py --capture {X} --plan {X}/mirror_plan.json --strict --strict-states")
NICE=["nice","-n","10"]
SIGNALS=(signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

def git(root, *args, **kw): return subprocess.run(["git","-C",str(root),*args], capture_output=True, text=True, check=True, **kw).stdout
def status(root): return git(root, "status", "--porcelain", "--untracked-files=all", "--", TREE, *KEEP)

def saved(bak):
    files={f: bak/Path(f).name for f in KEEP if (bak/Path(f).name).exists()}
    if (bak/"tree").exists(): files.update({f"{TREE}/{p.relative_to(bak/'tree').as_posix()}": p for p in (bak/"tree").rglob("*") if p.is_file()})
    return files

def put_back(root, bak):
    tree=root/TREE
    if not bak.exists(): return
    if (bak/"tree").exists():
        if tree.exists(): shutil.rmtree(tree)
        assert not tree.exists()
        shutil.move(bak/"tree", tree)
    for f in KEEP:
        if (bak/Path(f).name).exists(): shutil.copy2(bak/Path(f).name, root/f)
    shutil.rmtree(bak)

def recover(root, bak):
    files=saved(bak)
    head={path: meta.split()[2] for meta, path in (e.split("\t", 1) for e in git(root, "ls-tree", "-rz", "HEAD", "--", TREE, *KEEP).split("\0") if e)}
    shas=git(root, "hash-object", "--stdin-paths", input="".join(f"{p}\n" for p in files.values())).split()
    tree_set={f for f in head if f.startswith(TREE+"/")}
    if any(head.get(f)!=h for f,h in zip(files, shas)) or ((bak/"tree").exists() and tree_set!={f for f in files if f.startswith(TREE+"/")}):
        sys.exit(f"leftover backup {bak} (a killed run) differs from HEAD; put it back by hand (tree -> {TREE}, files -> app/lib, app/tsconfig.json), then delete it")
    print(f"restoring leftover backup {bak} (matches HEAD)", flush=True)
    put_back(root, bak)

@contextmanager
def preserved(root):
    root=Path(root); scratch=root/SCRATCH; scratch.mkdir(parents=True, exist_ok=True)
    lock=open(root/LOCK,"w")
    try: fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: lock.close(); sys.exit(f"busy: another mirror check holds {LOCK}")
    try:
        bak=scratch/"bak"; tree=root/TREE
        if bak.exists(): recover(root, bak)
        before=status(root)
        siblings=[tree.with_name(tree.name+s) for s in (".tmp",".old")]
        stray=[s for s in siblings if not s.exists()]
        had_tree=tree.exists()
        def stop(sig, _): raise SystemExit(128+sig)
        prior={s: signal.getsignal(s) for s in SIGNALS}
        signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        for s in (signal.SIGTERM, signal.SIGHUP): signal.signal(s, stop)
        try:
            bak.mkdir()
            for f in KEEP:
                if (root/f).exists(): shutil.copy2(root/f, bak/Path(f).name)
            if had_tree: shutil.move(tree, bak/"tree")
            signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
            yield
        finally:
            for s in prior: signal.signal(s, signal.SIG_IGN)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
            if not had_tree and tree.exists(): shutil.rmtree(tree)
            for s in stray:
                if s.exists(): shutil.rmtree(s)
            put_back(root, bak)
            for s, h in prior.items(): signal.signal(s, h)
            after=status(root)
            if after!=before: sys.exit(f"guarded paths changed by the run:\nbefore:\n{before}after:\n{after}")
    finally: lock.close()

def run(*cmd, **kw):
    print("$", " ".join(cmd), flush=True)
    return subprocess.run([*NICE, *cmd], cwd=REPO, **kw).returncode

@contextmanager
def next_dev():
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT))==0: sys.exit(f"port {PORT} is taken; stop that server first")
    log=open(REPO/SCRATCH/"next.log","w")
    env={**os.environ, "NEXT_DIST_DIR":DIST}
    p=subprocess.Popen([*NICE,"pnpm","exec","next","dev","--webpack","-p",str(PORT)], cwd=REPO/"app", env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        for _ in range(180):
            if p.poll() is not None: sys.exit(f"next dev exited {p.returncode}; see {SCRATCH}/next.log")
            try:
                urllib.request.urlopen(f"http://localhost:{PORT}{WARM[0]}", timeout=120); break
            except Exception: time.sleep(1)
        else: sys.exit("next dev never answered")
        warm()
        yield
    finally:
        try: os.killpg(p.pid, signal.SIGTERM); p.wait(15)
        except Exception:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        log.close()

def warm():
    sys.path.insert(0, str(HERE))
    from playwright.sync_api import sync_playwright
    from mocks import BASE, LAUNCH, Relay, new_context
    with sync_playwright() as p:
        b=p.chromium.launch(args=LAUNCH); pg=new_context(b, Relay(lambda *_: None)).new_page()
        for path in WARM*2:
            pg.goto(f"{BASE}{path}", wait_until="load", timeout=120000); pg.wait_for_timeout(3000)
        b.close()

def main():
    py=str(REPO/"venv/bin/python"); X=FIXTURE; checks=HERE.relative_to(REPO)
    with preserved(REPO):
        if run(py, f"{checks}/derive_fixture.py") or run(*(a.replace("{X}", X) for a in GENERATE)):
            sys.exit("fixture tree not generated")
        with next_dev():
            env={**os.environ, "PORT":str(PORT)}
            todo=sys.argv[1:] or CHECKS
            codes={c: run(py, f"{checks}/{shlex.split(c)[0]}", *shlex.split(c.replace("{X}", X))[1:], env=env) for c in todo}
    print("mock stack:", ", ".join(f"{k} {'ok' if c==0 else f'exit {c}'}" for k,c in codes.items()))
    sys.exit(1 if any(codes.values()) else 0)

if __name__=="__main__": main()
