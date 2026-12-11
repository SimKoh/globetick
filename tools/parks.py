"""Erzeugt eine Rangliste der Nationalparks mit vereinfachten Grenzen.

Kandidaten: alle Wikidata-Objekte, die ein Nationalpark sind (P31/P279* Q46169, also auch
„Nationalpark der USA“, „Nationalpark Südafrikas“ usw.),
mit Koordinaten und nicht aufgelöst. Rangfolge: Zahl der Wikipedia-Sprachversionen.
Grenzen: OpenStreetMap-Relation aus Wikidata (P402), geladen über Overpass
(hier auf GitHub mit beliebig vielen Versuchen, nicht in der App), dann
zu Ringen zusammengesetzt und vereinfacht (etwa 300 m Genauigkeit).
"""
import difflib, json, math, os, re, subprocess, time, unicodedata, urllib.parse, urllib.request

WD = 'https://query.wikidata.org/sparql'
OVP = ['https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter',
       'https://maps.mail.ru/osm/tools/overpass/api/interpreter']
UA = 'GlobetickBot/1.3 (https://simkoh.github.io/globetick; github.com/SimKoh/globetick)'
BOUNDS = 9000      # Grenzen für die bekanntesten n Parks laden
TOL = 0.003        # Vereinfachung in Grad (etwa 300 m)
log = []
T0 = time.time()
BUDGET = 44 * 60   # danach abbrechen; der nächste Durchlauf macht weiter
try:
    _old = json.load(open('parks.json'))
    OLD = {o['id']: o['rings'] for o in _old['items'] if o['rings']}
    NOGEO = set(_old.get('nogeo', []))   # schon erfolglos per wikidata-Tag gesucht
except Exception:
    OLD, NOGEO = {}, set()


def post(url, params, tries=4, timeout=200):
    data = urllib.parse.urlencode(params).encode()
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers={
            'User-Agent': UA, 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            print('  Fehler', url[:40], str(e)[:120], flush=True)
            time.sleep(10 * (i + 1))
    return None


qid = lambda u: u.rsplit('/', 1)[1]

# 1) Kandidaten
q = ('SELECT ?i ?s ?co ?osm WHERE { ?t wdt:P279* wd:Q46169. ?i wdt:P31 ?t; wikibase:sitelinks ?s; wdt:P625 ?co. '
     'FILTER NOT EXISTS { ?i wdt:P576 [] } OPTIONAL { ?i wdt:P402 ?osm } }')
res = post(WD, {'query': q, 'format': 'json'})['results']['bindings']
cand = {}
for b in res:
    i = qid(b['i']['value'])
    c = cand.setdefault(i, {'links': int(b['s']['value']), 'co': b['co']['value'], 'osm': ''})
    if 'osm' in b and not c['osm'] and b['osm']['value'].isdigit():
        c['osm'] = b['osm']['value']
# Nationalparks, die Wikidata unter einer anderen Art führt (z. B. „National Park and Preserve“)
FORCE = ['Lake Clark National Park and Preserve', 'New River Gorge National Park and Preserve', 'Virgin Islands National Park',
         'Gates of the Arctic National Park and Preserve', 'Glacier Bay National Park and Preserve', 'Katmai National Park and Preserve',
         'Wrangell–St. Elias National Park and Preserve', 'Denali National Park and Preserve', 'Great Sand Dunes National Park and Preserve',
         'Chiricahua National Monument', 'Chiricahua National Park']
q2 = ('SELECT ?i ?s ?co ?osm WHERE { VALUES ?l { %s } ?i rdfs:label ?l; wikibase:sitelinks ?s; wdt:P625 ?co. '
      'OPTIONAL { ?i wdt:P402 ?osm } }') % ' '.join('"%s"@en' % x for x in FORCE)
for b in (post(WD, {'query': q2, 'format': 'json'}) or {}).get('results', {}).get('bindings', []):
    i = qid(b['i']['value'])
    if i not in cand:
        cand[i] = {'links': int(b['s']['value']), 'co': b['co']['value'], 'osm': b['osm']['value'] if 'osm' in b and b['osm']['value'].isdigit() else ''}
        log.append('ergänzt: ' + i)
log.append(f'Kandidaten: {len(cand)}, davon mit OSM-Relation: {sum(1 for c in cand.values() if c["osm"])}')
print(log[-1], flush=True)
ranked = sorted(cand, key=lambda i: cand[i]['links'], reverse=True)


# 2) Namen und Land
def details(ids):
    out = {}
    for k in range(0, len(ids), 200):
        chunk = ' '.join('wd:' + i for i in ids[k:k + 200])
        q = ('SELECT ?i (SAMPLE(?de) AS ?d) (SAMPLE(?en) AS ?e) (SAMPLE(?cc) AS ?c) WHERE {'
             f' VALUES ?i {{ {chunk} }}'
             ' OPTIONAL { ?i rdfs:label ?de. FILTER(LANG(?de)="de") }'
             ' OPTIONAL { ?i rdfs:label ?en. FILTER(LANG(?en)="en") }'
             ' OPTIONAL { ?i wdt:P17/wdt:P297 ?cc } } GROUP BY ?i')
        r = post(WD, {'query': q, 'format': 'json'})
        for b in (r or {}).get('results', {}).get('bindings', []):
            g = lambda x: b[x]['value'] if x in b else ''
            out[qid(b['i']['value'])] = {'de': g('d'), 'en': g('e'), 'cc': g('c')}
        time.sleep(1)
    return out


det = details(ranked)


# 2b) Doppelte und Unterteile entfernen (der bekanntere Eintrag bleibt)
GEN = re.compile(r'taman nasional|nationaal park|nasjonalpark|parque nacional natural|parque nacional|parc national|parco nazionale|national park complex|national ?park|nationalpark|nacional|national|precinct|complex|park')
DIR = re.compile(r'north|south|east|west|upper|lower|nord|sud|ost|west')  # Nord- und Südteil sind verschiedene Parks
DROP = re.compile(r'unnamed|project|kernzone|au(ss|ß)enzone|conservation (park|area|unit)|national monument|tiger reserve|forest reserve|nature reserve', re.I)


def corn(s):
    s = unicodedata.normalize('NFD', (s or '').lower())
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = GEN.sub('', re.sub(r'\(.*?\)', '', s))
    return re.sub(r'[^a-z0-9]', '', s)


def ll_of(i):
    a = cand[i]['co'].replace('Point(', '').replace(')', '').split()
    return float(a[0]), float(a[1])


def km(a, b):
    r = math.pi / 180
    h = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


# Neu ernannte Nationalparks, die Wikidata noch unter altem Namen führt
_chir = ('Chiricahua-Nationalpark', 'Chiricahua National Park')  # seit 20.10.2026
NEWNP = {'chiricahua national monument': _chir, 'chiricahua national park': _chir}
for _d in det.values():
    _n = NEWNP.get(_d.get('en', '').lower())
    if _n:
        _d['de'], _d['en'] = _n
MANUAL = {'Q80344'}  # Berg Olymp: der Berg selbst, der Park ist „Nationalpark Olympos“
kept, grid, dups = [], {}, []
for i in ranked:
    if i in MANUAL:
        dups.append([i, '', '', 'manuell']); continue
    d = det.get(i, {})
    name = d.get('de') or d.get('en') or ''
    us_other = d.get('cc') == 'US' and 'national park' not in d.get('en', '').lower() and 'nationalpark' not in name.lower()
    if not name or us_other or DROP.search(name) or DROP.search(d.get('en', '')):
        dups.append([i, name, '', 'Name']); continue
    try:
        p = ll_of(i)
    except Exception:
        continue
    ci, cc = corn(name), d.get('cc', '')
    conj = bool(re.search(r' und | and |, ', name))
    key = (round(p[0]), round(p[1]))
    hit = None
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for k in grid.get((key[0] + dx, key[1] + dy), []):
                dk = det.get(k, {}); ck = corn(dk.get('de') or dk.get('en') or '')
                dd = km(p, ll_of(k)); same = cc == dk.get('cc', '')
                if dd < 1.5 and same and ci and ck and (ci in ck or ck in ci):
                    hit = k
                elif dd < 60 and same and ci and ck and (ci == ck or (difflib.SequenceMatcher(None, ci, ck).ratio() >= 0.9
                        and DIR.sub('', ci) != DIR.sub('', ck))):
                    hit = k
                elif dd < 60 and conj and len(ck) > 3 and ck in ci:
                    hit = k
                if hit:
                    break
            if hit:
                break
        if hit:
            break
    if hit:
        dups.append([i, name, hit, (det.get(hit, {}).get('de') or det.get(hit, {}).get('en') or '')])
        if not cand[hit]['osm'] and cand[i]['osm']:
            cand[hit]['osm'] = cand[i]['osm']
        continue
    kept.append(i); grid.setdefault(key, []).append(i)
log.append(f'Doppelte/Unterteile entfernt: {len(dups)}, bleiben: {len(kept)}')
print(log[-1], flush=True)
ranked = kept


# 3) Grenzen: Wege einer Relation zu Ringen zusammensetzen
def rings_from(rel):
    segs = [[(p['lon'], p['lat']) for p in m.get('geometry', []) if p]
            for m in rel.get('members', []) if m.get('type') == 'way' and m.get('role') in ('outer', '') and m.get('geometry')]
    segs = [s for s in segs if len(s) > 1]
    rings = []
    while segs:
        ring = segs.pop(0)
        grew = True
        while ring[0] != ring[-1] and grew:
            grew = False
            for k, s in enumerate(segs):
                if s[0] == ring[-1]:
                    ring += s[1:]
                elif s[-1] == ring[-1]:
                    ring += s[::-1][1:]
                elif s[-1] == ring[0]:
                    ring = s[:-1] + ring
                elif s[0] == ring[0]:
                    ring = s[::-1][:-1] + ring
                else:
                    continue
                segs.pop(k)
                grew = True
                break
        if ring[0] == ring[-1] and len(ring) >= 4:
            rings.append(ring)
    return rings


def dp(pts, tol):
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        L = dx * dx + dy * dy
        best, bi = -1, -1
        for k in range(a + 1, b):
            x, y = pts[k]
            if L == 0:
                d = (x - x1) ** 2 + (y - y1) ** 2
            else:
                t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / L))
                d = (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2
            if d > best:
                best, bi = d, k
        if best > tol * tol:
            keep[bi] = True
            stack += [(a, bi), (bi, b)]
    return [p for p, k in zip(pts, keep) if k]


def area_km2(r):
    a, rad = 0, math.pi / 180
    for i in range(len(r) - 1):
        a += (r[i + 1][0] - r[i][0]) * rad * (2 + math.sin(r[i][1] * rad) + math.sin(r[i + 1][1] * rad))
    return abs(a * 6378.137 ** 2 / 2)


def simplify(rings):
    out = []
    for r in rings:
        s = dp(r, TOL)
        if len(s) < 4:  # sehr kleine Fläche: Umriss als Rechteck
            xs, ys = [p[0] for p in r], [p[1] for p in r]
            s = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys)), (min(xs), min(ys))]
        out.append([[round(x, 3), round(y, 3)] for x, y in s])
    return out


top = ranked[:BOUNDS]
geo, failed = {i: OLD[i] for i in top if i in OLD}, []
want = [i for i in top if cand[i]['osm']]
want = [i for i in want if i not in geo]
log.append(f'aus letztem Durchlauf: {len(geo)}, noch zu laden: {len(want)}')
print(log[-1], flush=True)
t = time.time()
for k in range(0, len(want), 20):
    if time.time() - T0 > BUDGET:
        log.append('Zeitlimit erreicht, Rest im nächsten Durchlauf'); print(log[-1]); break
    ids = want[k:k + 20]
    q = '[out:json][timeout:300];rel(id:%s);out geom;' % ','.join(cand[i]['osm'] for i in ids)
    r = None
    for attempt in range(6):
        if time.time() - T0 > BUDGET:
            break
        for u in OVP:
            r = post(u, {'data': q}, tries=1, timeout=180)
            if r is not None:
                break
        if r is not None:
            break
        time.sleep(30)
    if r is None:
        failed += ids
        continue
    byrel = {str(e['id']): e for e in r.get('elements', []) if e.get('type') == 'relation'}
    for i in ids:
        e = byrel.get(cand[i]['osm'])
        rings = rings_from(e) if e else []
        if rings:
            geo[i] = simplify(rings)
    print('Grenzen', k + len(ids), '/', len(want), f'{time.time() - t:.0f} s', 'gefunden', len(geo), flush=True)
    time.sleep(2)
log.append(f'Grenzen über P402: {len(geo)}, fehlgeschlagen: {len(failed)}')
print(log[-1], flush=True)


# 3b) Ohne Verknüpfung in Wikidata: in OpenStreetMap nach dem Tag wikidata=Q... in der Nähe suchen
def rings_any(e):
    if e.get('type') == 'way':
        g = [(p['lon'], p['lat']) for p in e.get('geometry', []) if p]
        return [g] if len(g) >= 4 and g[0] == g[-1] else []
    return rings_from(e)


def lonlat(i):
    a = cand[i]['co'].replace('Point(', '').replace(')', '').split()
    return float(a[0]), float(a[1])


rest = [i for i in top if i not in geo and i not in NOGEO and i not in failed]
found = 0
for k in range(0, len(rest), 10):
    if time.time() - T0 > BUDGET:
        log.append('Zeitlimit bei der Suche per wikidata-Tag'); print(log[-1]); break
    ids = rest[k:k + 10]
    parts = []
    for i in ids:
        try:
            lon, lat = lonlat(i)
        except Exception:
            continue
        parts.append(f'rel(around:100000,{lat},{lon})["wikidata"="{i}"];way(around:100000,{lat},{lon})["wikidata"="{i}"];')
    q = '[out:json][timeout:200];(' + ''.join(parts) + ');out geom;'
    r = None
    for u in OVP:
        r = post(u, {'data': q}, tries=2, timeout=220)
        if r is not None:
            break
    if r is None:
        continue
    by = {}
    for e in r.get('elements', []):
        w = (e.get('tags') or {}).get('wikidata')
        if w in ids:
            rg = rings_any(e)
            if rg and (w not in by or e.get('type') == 'relation'):
                by[w] = rg
    for i in ids:
        if i in by:
            geo[i] = simplify(by[i]); found += 1
        else:
            NOGEO.add(i)
    time.sleep(2)
log.append(f'per wikidata-Tag gefunden: {found}, ohne Grenze: {len(NOGEO)}, Grenzen gesamt: {len(geo)}')
print(log[-1], flush=True)

# 4) Ausgabe
out = []
for rank, i in enumerate(ranked, 1):
    c, d = cand[i], det.get(i, {})
    a = c['co'].replace('Point(', '').replace(')', '').split()
    try:
        lon, lat = float(a[0]), float(a[1])
    except Exception:
        continue
    g = geo.get(i)
    out.append({'rank': rank, 'id': i, 'name': d.get('de') or d.get('en') or i, 'en': d.get('en', ''),
                'cc': d.get('cc', ''), 'lon': round(lon, 4), 'lat': round(lat, 4), 'links': c['links'],
                'osm': c['osm'], 'km2': round(sum(area_km2(r) for r in g)) if g else 0,
                'pts': sum(len(r) for r in g) if g else 0, 'rings': g or []})
json.dump({'generated': time.strftime('%Y-%m-%d %H:%M'), 'complete': all(i in geo or i in NOGEO for i in top),
           'log': log, 'nogeo': sorted(NOGEO), 'dups': dups, 'items': out},
          open('parks.json', 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
print('fertig:', len(out), 'mit Grenzen:', sum(1 for o in out if o['rings']))

# 5) Kompakte Datei für die App (parks.txt), eine Zeile je Park nach Rang:
#    Wikidata-ID|Name|Land|Breite|Länge|Grenze
#    Grenze: Ringe durch ; getrennt, je Ring x0,y0,dx1,dy1,... in Tausendstel Grad (erster Punkt absolut)
def enc(ring):
    v, px, py = [], 0, 0
    for k, (x, y) in enumerate(ring[:-1]):
        X, Y = round(x * 1000), round(y * 1000)
        v += [X, Y] if k == 0 else [X - px, Y - py]
        px, py = X, Y
    return ','.join(map(str, v))


n = 0
with open('parks.txt', 'w', encoding='utf-8') as f:
    for o in out:
        if o['name'] == o['id']:
            continue
        name = o['name'].replace('|', '/').replace('\n', ' ')
        f.write('%s|%s|%s|%s|%s|%s\n' % (o['id'], name, o['cc'], round(o['lat'], 3), round(o['lon'], 3),
                                        ';'.join(enc(r) for r in o['rings'])))
        n += 1
print('parks.txt:', n, os.path.getsize('parks.txt') // 1024, 'KB')
if os.environ.get('GITHUB_ACTIONS'):
    subprocess.run(['git', 'add', 'parks.json', 'parks.txt'], check=False)
