"""Direct addresses for the bitmap logos of logos.json, for the map: a step of the assembly (monthly.sh).

    python3 tools/logo_urls.py OUT/data/logos.json

wikidata.py gives a bitmap as commons.wikimedia.org/wiki/Special:FilePath/NAME?width=120 (the picture itself when it is smaller).
That is a redirect without CORS, which a canvas, and so the map's station icons, can't use. `map` holds the addresses on
upload.wikimedia.org, whose folders come from the MD5 of the file's name: [the 120 px thumbnail, the picture itself].
`file` is the site's own copy, for the logos in data/logos (free files of Wikimedia Commons; data/logos/SOURCES.tsv says from where).
"""
import hashlib, json, os, re, sys, urllib.parse
p = sys.argv[1]; g = json.load(open(p)); n = 0
for v in g.values():
    m = re.search(r'/Special:FilePath/([^?]+)', v.get('url') or '')
    if not m: continue
    f = urllib.parse.unquote(m[1]).replace(' ', '_'); f = f[:1].upper() + f[1:]; h = hashlib.md5(f.encode()).hexdigest(); q = urllib.parse.quote(f)
    at, own = 'https://upload.wikimedia.org/wikipedia/commons/', f'{h[0]}/{h[:2]}/{q}'
    v['map'] = [f'{at}thumb/{own}/120px-{q}' + ('.png' if f.lower().endswith('.svg') else ''), at + own]; n += 1
own = 0
for k, v in g.items():
    f = 'data/logos/' + k.replace(':', '_') + '.png'
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', f)): v['file'] = f; own += 1
print('logos with a copy on the site:', own)
json.dump(g, open(p, 'w'), ensure_ascii=False, separators=(',', ':')); print('bitmap logos with a direct address:', n)
