import os
from mocks import HERE, SCRATCH, shared

base=shared("mock_stack")
TREE="app/public/loyalfans-mirror"
LIBS=("app/lib/loyalfans-mirror-pages.ts","app/lib/loyalfans-mirror-build.ts")
FIXTURE=f"{SCRATCH}/fixture-capture"
vars(base).update(HERE=base.Path(HERE), TREE=TREE, LIBS=LIBS, KEEP=(*LIBS,"app/tsconfig.json"), SCRATCH=SCRATCH, FIXTURE=FIXTURE,
    DIST=".next/loyalfans-mock-check", WARM=("/loyalfans-manager/home","/loyalfans-manager","/loyalfans-manager/home"),
    GENERATE=("node","scripts/loyalfans-mirror.mjs","--capture","{X}","--plan","{X}/plan.json","--openers","{X}/openers.json","--links","{X}/links.json","--ui-text","{X}/ui-text.json","--supplied","{X}/supplied.json","--out",TREE,"--lib","app/lib"),
    CHECKS=("render.py --supplied {X}/supplied.json --plan {X}/plan.json","navigate.py","dark.py","clickall.py"))

if __name__=="__main__": base.main()
