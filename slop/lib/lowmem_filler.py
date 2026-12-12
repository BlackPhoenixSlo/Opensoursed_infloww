import os
import sys
import time


def main(mb: int, out: str) -> None:
    parent = os.getppid()
    buf = bytearray(mb << 20)
    buf[::4096] = b"\1" * len(range(0, len(buf), 4096))
    with open("/proc/self/status") as f:
        rss = next(line.split()[1] for line in f if line.startswith("VmRSS:"))
    with open(out, "w") as f:
        f.write(rss)
    while os.getppid() == parent:
        time.sleep(1)


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
