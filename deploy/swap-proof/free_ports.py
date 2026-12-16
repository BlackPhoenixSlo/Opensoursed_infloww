import random
import socket
import sys

off = int(sys.argv[1])
for _ in range(200):
    b = random.randrange(20000, 59000)
    ports = [b, b + 1, b + 2, b + 3, b + off, b + 1 + off]
    free = True
    for p in ports:
        s = socket.socket()
        try:
            s.bind(("0.0.0.0", p))
        except OSError:
            free = False
        finally:
            s.close()
    if free:
        print(*ports[:4])
        sys.exit(0)
sys.exit(1)
