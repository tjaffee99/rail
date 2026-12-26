"""Byte offset at which the nodes of a sorted planet file end (nodes, then ways, then relations), found over HTTP by
bisection on its blobs: pass 2 fetches nodes only, so it can stop there (stream_planet.py URL TMP <offset>).

    python3 tools/world/planet_nodes_end.py URL        -> offset of the first blob that holds a way
"""
import re, sys, urllib.request, zlib
URL = sys.argv[1]
size = int(urllib.request.urlopen(urllib.request.Request(URL, method='HEAD'), timeout=60).headers['Content-Length'])
def get(a, n):
    for k in range(6):
        try: return urllib.request.urlopen(urllib.request.Request(URL, headers={'Range': f'bytes={a}-{min(size, a + n) - 1}'}), timeout=120).read()
        except Exception as e: err = e
    raise err
def varint(b, i):
    v = s = 0
    while True:
        c = b[i]; v |= (c & 127) << s; s += 7; i += 1
        if c < 128: return v, i
def fields(b):
    i = 0
    while i < len(b):
        k, i = varint(b, i); w = k & 7
        if w == 0: v, i = varint(b, i)
        elif w == 2: n, i = varint(b, i); v = b[i:i + n]; i += n
        elif w == 1: v = b[i:i + 8]; i += 8
        elif w == 5: v = b[i:i + 4]; i += 4
        else: raise ValueError(w)
        yield k >> 3, v
def blob_at(pos):
    """(start, end, kind) of the first whole blob at or after pos; kind 'n' if it holds nodes, else 'w' / 'r'."""
    buf = get(pos, 40 << 20 if pos else 1 << 20)
    for m in re.finditer(rb'\x0a\x07OSMData', buf):
        a = m.start() - 4; hl = int.from_bytes(buf[a:a + 4], 'big')
        if a < 0 or not 9 < hl < 200: continue
        try: size_ = dict(fields(buf[a + 4:a + 4 + hl]))[3]
        except Exception: continue
        end = a + 4 + hl + size_
        if end > len(buf): break
        try:
            f = dict(fields(buf[a + 4 + hl:end])); raw = f.get(1) or zlib.decompress(f[3])
            grp = next(v for k, v in fields(raw) if k == 2); k = next(k for k, v in fields(grp))
        except Exception: continue
        return pos + a, pos + end, 'n' if k in (1, 2) else 'w' if k == 3 else 'r'
    raise SystemExit(f'no blob after {pos}')
lo, hi = 0, size                 # lo: nodes there; hi: no nodes from there on
while hi - lo > 64 << 20:
    mid = (lo + hi) // 2; a, b, k = blob_at(mid)
    if k == 'n': lo = b
    else: hi = mid
while True:                      # walk the last stretch blob by blob
    a, b, k = blob_at(lo)
    if k != 'n': break
    lo = b
print(a)
