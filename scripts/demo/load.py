import sys
import threading
import time
import urllib.request

sys.path.insert(0, "scripts")
from e2e_test import PORTFOLIO, User

B = "http://127.0.0.1:8088/api"
end = time.time() + 110
n = [0, 0]
lat = []
err = []
T = [
    "tenants documenting flat damage",
    "choir rehearsal attendance",
    "bike repair bookings",
    "lab equipment reservations",
    "student meal sharing",
    "allotment watering rotas",
    "podcast transcript search",
    "thesis citation checking",
]


def user(i):
    try:
        u = User(B, f"load{i}")
        u.start()
        u.ok("PUT", "/profile", PORTFOLIO)
        k = 0
        while time.time() < end:
            t = time.time()
            r = u.wait(
                u.ok("POST", "/validate", {"idea_text": f"A web app for {T[i]}, edition {k} {T[(i + k) % 8]}"})[
                    "run_id"
                ]
            )
            lat.append(time.time() - t)
            n[1] += r["state"] == "DONE"
            k += 1
    except Exception as e:
        err.append(repr(e)[:150])


def get():
    while time.time() < end:
        try:
            urllib.request.urlopen(B + "/health", timeout=10).read()
            n[0] += 1
        except Exception as e:
            err.append(repr(e)[:80])


ts = [threading.Thread(target=user, args=(i,)) for i in range(8)] + [threading.Thread(target=get) for _ in range(24)]
[t.start() for t in ts]
[t.join() for t in ts]
lat.sort()
print(
    f"110 s, 8 users validating in a loop + 24 clients on /health: {n[1]} runs done, median {lat[len(lat) // 2]:.1f}s max {lat[-1]:.1f}s (includes 2 s polling); {n[0]} health requests; errors {len(err)} {err[:3]}"
)
