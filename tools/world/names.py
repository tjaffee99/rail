"""Line names as people would read them. OSM's route names carry the mappers' working parts: a word for "line" in the local
language with its number lost ("Linia tramwajowa nr: A – B"), train numbers, timetable numbers, station codes, and words the
romanisation left as they were ("Prymiskyi Train"). assemble.py passes every line's English name through tidy().

    python3 tools/world/names.py build/full.json      lists what it would change
"""
import json, re, sys

# what stands before the colon -> what to say instead ({} the line's number; the colon goes when nothing is left)
TRAM, LINE, METRO = 'Tram {}', 'Line {}', 'Metro {}'
PREFIX = [
    (r'Linia tramwajowa nr|Stra(?:ß|ss)enbahnlinie|Stra(?:ß|ss)enbahn(?: Linie)?|Spårvagn|Tramvaynyy|Tramvai|Tramvaj|Shvydkisnyi Tram|Tram|Yoʻnalish soni', TRAM),
    (r'Linja|Linija|Linje|Linha|Línea|Linea|Ligne|Magistrala', LINE),
    (r'Métro Ligne|Metroliniya M?|Metropolitana M?|Métro M?', METRO),
    (r'Zhelezopatna Line|Zheleznodorozhnaya Line|Pryharadny Dyzieltsiahnik|Prymiskyi Train(?: \(.*?\))?|Vozovi|Train (?:Ap|T)|train ARST|Regionaltog|Lokaltog|Servizio ferroviario suburbano', ''),
    (r'Nichnyi Train', 'Night train'), (r'Mizhnarodnyi Train', 'International train'), (r'Dvukhetazhnyy', 'Double-decker'),
    (r'Dnevnoy Ekspress', 'Day Express'), (r'Intersiti\+', 'Intercity+'), (r'Transilien Ligne RER ([A-E])', r'RER \1'), (r'Transilien Ligne ([A-Z])', r'Transilien \1')]
PREFIX = [(re.compile(f'^(?:{p})$'), t) for p, t in PREFIX]
NUMBERED = {'CZ', 'SK', 'PL', 'AT', 'KP', 'TH', 'UA', 'RS'}       # countries whose railway names start or end with a timetable or train number
SAY = {'Regonalbahn': 'Regionalbahn', 'Golov.': 'Golovnyi', 'Holov.': 'Holovnyi', '-Pas.': '-Pasazhyrskyi'}
SAME = {
    'Keihin Electric Railway – Toei Asakusa Line Kai Toku – Keisei-Narita Airport Access': 'Haneda Airport – Narita Airport Access Express',
    'Linie kolejowe PKP Szybkiej Kolei Miejskiej w Trójmieście': 'SKM Tricity S2', 'Linia tramwajowa turystyczna nr': 'Tourist tram 0',
    '916 Répce IC': 'Répce IC', '301 ION to Fairway': '301 ION', '6 Eylül - 17 Eylül Ekspresleri': '6 Eylül – 17 Eylül Express',
    'Prigorodnoe Zheleznodorozhnoe Soobshchenie Irkutska': 'Irkutsk Suburban Railway', 'Qala Mangyndaghy Elektr Poyyzy': 'City Electric Train'}

def tidy(en, ref='', kind='', cc='', ends=None):
    """The line's English name without its working parts; the same name when it has none. ends: its first and last station."""
    n = ' '.join((en or '').split())
    if not n: return n
    if n in SAME: return SAME[n]
    for a, b in SAY.items(): n = n.replace(a, b)
    ref = (ref or '').strip()
    if ends and re.match(r'^\d+ \(Os \d+xx\)$', n): return ' – '.join(ends)      # "116 (Os 26xx)": only train numbers
    n = re.sub(r'^(?:Linie|Linia) (?=\d+\w?$)', 'Line ', n); n = re.sub(r'^Tramwaj (?=T?\d+$)', 'Tram ', n)
    n = re.sub(r'^Linia metra M$', f'Metro {ref}', n); n = re.sub(r'^(?:Nichnyi) Train (?=\d)', 'Night train ', n)
    n = re.sub(r'^Firmovyi Train (?=\d)', 'Train ', n); n = re.sub(r'^Mizhnarodniy Train (?=\d)', 'International train ', n)
    if cc == 'CA': n = re.sub(r'^(\d+[AB]?)(?:/\d+)? (\S.*?) to \S.*$', r'\1 \2', n)        # "505 Dundas to Dundas West Station"
    m = re.match(r'^([^:]{1,60}):\s+(.+)$', n)
    if m:
        pre, rest = m[1], m[2]
        hit = next(((p, t) for p, t in PREFIX if p.match(pre)), None)
        if hit:
            pre = hit[0].sub(hit[1].replace('{}', ref.replace('\\', '')), pre).strip()
            if pre in ('Line', 'Tram', 'Metro') and hit[1].endswith('{}'): pre = ''        # no number to give
        else:                           # "S-Bahn S: A – B", ref S2 -> "S-Bahn S2: A – B"; "TER Citi" stays
            d = re.search(r'(?:^|\s)([A-Z]{1,3})$', pre)
            if d and re.match(rf'^{d[1]}\s?\d', ref): pre = pre[:d.start(1)] + (ref if len(d[1]) > 2 else ref.replace(' ', ''))
        n = f'{pre}: {rest}' if pre else rest
    m = re.match(r'^(.*?)\s*\(([^()]*)\)$', n)
    if m and ref and m[2] == ref:        # "Tramvai (7)" -> "Tram 7", "S-Bahn S (S 5)" -> "S-Bahn S5"
        if re.fullmatch(r'Tramvai|Tramvaj|Tram', m[1]): return f'Tram {ref}'
        d = re.fullmatch(r'(.*\s)([A-Z]{1,2})', m[1])
        if d and ref.startswith(d[2]): return d[1] + ref.replace(' ', '')
    if ref and cc != 'MM':              # its own number again at the end
        q = re.search(r'\s*\(([^()]*)\)$', n)
        if q and q[1].replace(' ', '').lower() == ref.replace(' ', '').lower() and len(n) - len(q[0]) > 3: n = n[:q.start()]
    if cc == 'PL': n = re.sub(r'^Linia kolejowa nr (\d+) ', r'Line \1: ', n)
    if cc in NUMBERED and kind in 'rsh':
        n = re.sub(r'^Os (?=\w)', '', n)
        n = re.sub(r'^Magistralna Pruga (\d+) ', r'Line \1: ', n)
        n = re.sub(r'^\d{2,5}(?:\s*[/,]\s*\d{2,5})*\s*(?=[^\W\d])(?!km\b)', '', n)
        n = re.sub(r'\s*\((?:Os )?\d{3}[a-z]?\)$', '', n)
        n = re.sub(r'\s+Prymiskyi Train(?:\s*\(.*\))?$', '', n)
        if '–' not in n: n = n.replace(' — ', ' – ').replace(' - ', ' – ')
    if cc == 'IN':
        n = re.sub(r'\b[A-Z]{2,5}(?:-[A-Z]{2,5})?/(?=[A-Z][a-z])', '', n)
        n = re.sub(r'\s+Single Electric(?:-Line)?$|\s*\(Doublette\)$', '', n)
    if cc == 'JP':
        n = re.sub(r'^JR(?=[A-Z][a-z])', 'JR ', n); n = re.sub(r'(?<=[a-z]) line(?=$|:)', ' Line', n)
    return n.replace(' — ', ' – ').strip() or en

def station(en):
    """"JR East Nippori" -> "Nippori"."""
    return re.sub(r'^JR (?:East|West|Central|Kyushu|Hokkaido|Shikoku) (?=\S)', '', en or '')

if __name__ == '__main__':
    d = json.load(open(sys.argv[1])); n = 0
    for l in d['lines']:
        if l[10] or l[12] < 0: continue
        cc = d['countries'][l[12]][0]; S = d['stations']
        t = tidy(l[2], l[3], l[0], cc, [S[l[6][0]][1], S[l[6][-1]][1]] if l[6] else None)
        if t != l[2]: n += 1; print(cc, l[0], l[3], '|', l[2], '->', t)
    print(n, 'names')
