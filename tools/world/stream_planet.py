"""Stream a big file over HTTP to stdout in byte ranges, each retried on its own, a few fetched ahead in parallel: a
connection reset in the middle of a 96 GB planet costs one range, not the pass. Ranges wait on disk in TMP (about
(ahead + 1) x 512 MB) and are deleted once written out.

    python3 tools/world/stream_planet.py URL TMP [END] | osmium ... -F pbf - ...      (END: stop at that byte offset)
"""
import os, sys, threading, time, urllib.request
URL, TMP = sys.argv[1], sys.argv[2]
CH, AHEAD = 512 << 20, int(os.environ.get('STREAM_AHEAD', '3'))
os.makedirs(TMP, exist_ok=True)
size = int(urllib.request.urlopen(urllib.request.Request(URL, method='HEAD'), timeout=60).headers['Content-Length'])
if len(sys.argv) > 3: size = min(size, int(sys.argv[3]))
n = (size + CH - 1) // CH
done = [threading.Event() for _ in range(n)]; err = []
def fetch(i):
    a, b = i * CH, min(size, (i + 1) * CH) - 1; p = os.path.join(TMP, f'{i}.part')
    for k in range(12):
        try:
            got = os.path.getsize(p) if os.path.exists(p) else 0
            if got < b - a + 1:
                req = urllib.request.Request(URL, headers={'Range': f'bytes={a + got}-{b}'})
                with urllib.request.urlopen(req, timeout=120) as r, open(p, 'ab') as f:
                    if r.status != 206: raise IOError(f'status {r.status}')
                    while True:
                        buf = r.read(1 << 20)
                        if not buf: break
                        f.write(buf)
            if os.path.getsize(p) == b - a + 1: done[i].set(); return
        except Exception as e:
            print(f'range {i}: {e!r}, retry {k + 1}', file=sys.stderr, flush=True); time.sleep(min(60, 5 * (k + 1)))
    err.append(i); done[i].set()
nxt = 0; lock = threading.Lock()
def worker():
    global nxt
    while True:
        with lock:
            i = nxt; nxt += 1
        if i >= n: return
        while i > written + AHEAD: time.sleep(0.5)     # no more than AHEAD ranges waiting on disk
        fetch(i)
written = 0
ts = [threading.Thread(target=worker, daemon=True) for _ in range(AHEAD)]
for t in ts: t.start()
out = sys.stdout.buffer
for i in range(n):
    done[i].wait()
    if i in err: sys.exit(f'range {i} failed')
    p = os.path.join(TMP, f'{i}.part')
    with open(p, 'rb') as f:
        while True:
            buf = f.read(8 << 20)
            if not buf: break
            out.write(buf)
    os.remove(p); written = i + 1
    if i % 20 == 0: print(f'streamed {i + 1}/{n} ranges', file=sys.stderr, flush=True)
out.flush()
