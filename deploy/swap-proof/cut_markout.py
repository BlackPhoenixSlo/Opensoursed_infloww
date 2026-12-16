import sys

s = open(sys.argv[1]).read()
for cut, keep in (('render relay-alt,app-alt || drop_temp "mark-out of $RELAY/$APP failed" 1\n', ""),
                  ('predrain "$RELAY"\nsleep "$MARKOUT_S"\n', 'predrain "$RELAY"\n')):
    if s.count(cut) != 1:
        sys.exit(f"cut_markout: {cut!r} not found once")
    s = s.replace(cut, keep)
open(sys.argv[2], "w").write(s)
