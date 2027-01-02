"""Direct addresses for the bitmap logos of logos.json, for the map: a step of the assembly (monthly.sh).

    python3 tools/logo_urls.py OUT/data/logos.json

wikidata.py gives a bitmap as commons.wikimedia.org/wiki/Special:FilePath/NAME?width=120 (the picture itself when it is smaller).
That is a redirect without CORS, which a canvas, and so the map's station icons, can't use. `map` holds the addresses on
upload.wikimedia.org, whose folders come from the MD5 of the file's name: [the 120 px thumbnail, the picture itself].
`file` is the site's own copy, for the logos in data/logos (data/logos/SOURCES.tsv says from where: c_ and wd_ are free files of Wikimedia Commons, w_ logos
that a Wikipedia shows under fair use, as does this noncommercial site, x_ logos from the operator's own site, likewise).

tools/world/ref/logos.json names the logos Wikidata has no answer for: {"<operator>|<country>": entry, "b:<train brand>": entry}, an
entry being the name of a file on Commons, the address of a picture elsewhere (x_ in data/logos), or "=<key>", another operator's logo, or "-", none.
"r:|<country>" is the state railway's, for railway lines with no operator in a country where nobody else runs trains. "wd:<item>" replaces the picture that Wikidata has for it.
The others go into logos.json as "n:<operator>|<country>", which the site looks up for a line without a logo key, and "b:<brand>".
"""
import hashlib, json, os, re, sys, urllib.parse
p = sys.argv[1]; g = json.load(open(p)); n = 0
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
def thumb(f):
    """120 px address of a Commons file; a bitmap may be smaller than that, so by way of Special:FilePath."""
    f = f.replace(' ', '_'); h = hashlib.md5(f.encode()).hexdigest(); q = urllib.parse.quote(f)
    return f'https://upload.wikimedia.org/wikipedia/commons/thumb/{h[0]}/{h[:2]}/{q}/120px-{q}.png' if f.lower().endswith('.svg') else f'https://commons.wikimedia.org/wiki/Special:FilePath/{q}?width=120'
g = {k: v for k, v in g.items() if k[:2] not in ('n:', 'b:', 'r:')}
for k, e in json.load(open(os.path.join(ROOT, 'tools/world/ref/logos.json'))).items():
    if k.startswith('_'): continue
    if e == '-':
        if k in g: g[k] = {'name': g[k]['name'], 'url': ''}
        continue
    at = g.get(e[1:]) if e[0] == '=' else {'url': e if e.startswith('http') else thumb(e)}
    if at and k[:3] == 'wd:' and k not in g: continue                       # no line uses it
    if at and k[:2] != 'b:' and '|' not in k: g[k] = {'name': g[k]['name'] if k in g else k, 'url': at['url']}; continue      # another picture than Wikidata's
    if at: g[k if k[:2] in ('b:', 'r:') else 'n:' + k] = {'name': k[2:] if k[:2] == 'b:' else e[1:] in g and g[e[1:]]['name'] or k.rsplit('|', 1)[0] if k[:2] == 'r:' else k.rsplit('|', 1)[0], 'url': at['url']}
    else: print('no logo', k, e)
for v in g.values():
    m = re.search(r'/Special:FilePath/([^?]+)', v.get('url') or '')
    if not m: continue
    f = urllib.parse.unquote(m[1]).replace(' ', '_'); f = f[:1].upper() + f[1:]; h = hashlib.md5(f.encode()).hexdigest(); q = urllib.parse.quote(f)
    at, own = 'https://upload.wikimedia.org/wikipedia/commons/', f'{h[0]}/{h[:2]}/{q}'
    v['map'] = [f'{at}thumb/{own}/120px-{q}' + ('.png' if f.lower().endswith('.svg') else ''), at + own]; n += 1
own = 0
def commons(u):
    """The file's name on Commons, or "en:<name>" for one that only a language's Wikipedia has."""
    m = re.search(r'/wikipedia/(?!commons)(\w+)/(?:thumb/)?\w/\w\w/([^/?]+)', u)
    if m: return m[1] + ':' + urllib.parse.unquote(m[2])
    m = re.search(r'/Special:FilePath/([^?]+)', u) or re.search(r'/commons/thumb/\w/\w\w/([^/]+)/', u) or re.search(r'/commons/\w/\w\w/([^/?]+)', u)
    f = urllib.parse.unquote(m[1]).replace(' ', '_') if m else ''; return f[:1].upper() + f[1:]
copy = lambda c, u='': 'x_' + hashlib.md5(u.encode()).hexdigest()[:10] if not c and u and 'wiki' not in u.split('/')[2] else c and ('w_' if re.match(r'[a-z]{2,3}:', c) else 'c_') + hashlib.md5(c.encode()).hexdigest()[:10]
have = lambda n_: n_ and not re.search(r'[|/]', n_) and os.path.exists(os.path.join(ROOT, f'data/logos/{n_}.png'))
name = lambda k: k.replace(':', '_')
by = {commons(v.get('url') or ''): name(k) for k, v in g.items() if have(name(k))}
for k, v in g.items():      # by the key, the same file's under another key, or c_ / w_<MD5 of commons()>
    c = commons(v.get('url') or '')
    for n_ in (name(k), c and by.get(c), copy(c, v.get('url') or '')):
        if have(n_): v['file'] = f'data/logos/{n_}.png'; own += 1; break
# a square or round mark instead of a wide logo, where there is one (ref/square.json: made and looked at by hand): the site shows
# the logos on square tiles. `sq`: 1 a logo that suits one, 2 a picture coloured to its edge, which fills it
S = json.load(open(os.path.join(ROOT, 'tools/world/ref/square.json')))
for v in g.values():
    f = os.path.basename(v.get('file') or '')
    if f in S['from']: f = S['from'][f][0]; v['file'] = f'data/logos/{f}'
    v.pop('sq', 0)
    if f in S['sq']: v['sq'] = S['sq'][f]
print('logos with a copy on the site:', own)
json.dump(g, open(p, 'w'), ensure_ascii=False, separators=(',', ':')); print('bitmap logos with a direct address:', n)
