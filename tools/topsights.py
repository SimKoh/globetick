"""Erzeugt eine Rangliste bekannter Sehenswürdigkeiten.

Kandidaten: Wikidata-Einträge, deren Typ eine der Kategorien unten ist oder eine
ihrer Unterarten (Mausoleum zählt z. B. als Grabmal, Hängebrücke als Brücke),
dazu alle UNESCO-Welterbestätten. Ausgeschlossen: Orte ohne Koordinaten, nicht
mehr existierende Orte, Siedlungen/Städte, Freizeitparks, Zoos, Aquarien und
eine kleine Sperrliste.

Rangfolge: Zahl der Fotos auf Wikimedia Commons, die in der Nähe aufgenommen
wurden (höchstens 500), plus Zahl der Wikipedia-Sprachversionen und ein kleiner
Bonus für hohe Besucherzahlen:
  score = log10(min(fotos,500)+10) + 0.8*log10(sprachen) + 0.3*max(0, log10(besucher)-6)

Weil das Zählen der Fotos länger dauert als ein Durchlauf darf, merkt sich das
Skript Kandidaten und Zählungen in topsights.json und macht beim nächsten
Durchlauf dort weiter ("complete": false, solange noch Orte fehlen).
"""
RUN = 4  # wird hochgezählt, um einen weiteren Durchlauf anzustoßen
import json, math, os, subprocess, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

JOB = 'parks'  # 'sights': Sehenswürdigkeiten neu berechnen, 'parks': nur tools/parks.py ausführen
if JOB == 'parks':
    import runpy
    runpy.run_path('tools/parks.py', run_name='__main__')
    if os.environ.get('GITHUB_ACTIONS'):
        subprocess.run(['git', 'add', 'parks.json'], check=False)
    raise SystemExit(0)

T0 = time.time()
BUDGET = 47 * 60       # Sekunden bis zum Abbruch der Geosuche (Workflow-Limit 60 min)
WD = 'https://query.wikidata.org/sparql'
CM = 'https://commons.wikimedia.org/w/api.php'
UA = 'GlobetickBot/1.3 (https://simkoh.github.io/globetick; github.com/SimKoh/globetick)'
TOP = 5000
MIN_LINKS = 12
CLASSES = {  # qid: (Bezeichnung, Mindestzahl Sprachversionen) – jeweils inkl. Unterarten
    'Q570116': ('Sehenswürdigkeit', 0), 'Q2319498': ('Wahrzeichen', 0), 'Q4989906': ('Denkmal', 0),
    'Q5003624': ('Gedenkstätte', 0), 'Q179700': ('Statue', 0),
    'Q33506': ('Museum', 0), 'Q839954': ('Ausgrabungsstätte', 0),
    'Q1081138': ('Historische Stätte', 0), 'Q23413': ('Burg', 0), 'Q751876': ('Schloss', 0),
    'Q16560': ('Palast', 0), 'Q57821': ('Festung', 0), 'Q12518': ('Turm', 0),
    'Q11303': ('Wolkenkratzer', 0), 'Q44539': ('Tempel', 0),
    'Q2977': ('Kathedrale', 0), 'Q163687': ('Basilika', 0),
    'Q16970': ('Kirche', 20), 'Q32815': ('Moschee', 0), 'Q44613': ('Kloster', 0), 'Q12280': ('Brücke', 0),
    'Q12323': ('Staudamm', 0), 'Q153562': ('Opernhaus', 0), 'Q483453': ('Brunnen', 0),
    'Q1107656': ('Garten', 0), 'Q22698': ('Park', 0), 'Q174782': ('Platz', 0),
    'Q15243209': ('Altstadtviertel', 0), 'Q8502': ('Berg', 25), 'Q8072': ('Vulkan', 0),
    'Q34038': ('Wasserfall', 0), 'Q150784': ('Schlucht', 0), 'Q35509': ('Höhle', 0),
    'Q35666': ('Gletscher', 0), 'Q40080': ('Strand', 0), 'Q37654': ('Markt', 0),
    'Q381885': ('Grabmal', 0), 'Q162875': ('Mausoleum', 0), 'Q193475': ('Megalith', 0),
}
EXCLUDE = {'Q11691': 'Börse', 'Q3918': 'Universität', 'Q194195': 'Freizeitpark', 'Q43501': 'Zoo', 'Q2281788': 'Aquarium'}
BLOCK = {'Q41150', 'Q2909160'}  # Jakobsweg, Tempel-Institut
WIDE = {'Park', 'Ausgrabungsstätte', 'Berg', 'Vulkan', 'Wasserfall', 'Schlucht', 'Gletscher', 'Höhle', 'Strand',
        'Garten', 'Staudamm', 'Altstadtviertel', 'Historische Stätte', 'Welterbe'}
CHECK = {'Q9141': 'Taj Mahal', 'Q676203': 'Machu Picchu', 'Q48435': 'Sagrada Família', 'Q44440': 'Golden Gate',
         'Q2981': 'Notre-Dame', 'Q4176': 'Kölner Dom', 'Q41225': 'Big Ben', 'Q5933': 'Westminster Abbey',
         'Q39671': 'Stonehenge', 'Q131013': 'Akropolis', 'Q83125': 'Tower Bridge', 'Q12501': 'Chichén Itzá'}
CONFIG = json.dumps([sorted(CLASSES.items()), sorted(EXCLUDE), sorted(BLOCK), MIN_LINKS], ensure_ascii=False)
log = []


def say(s):
    log.append(s); print(s, flush=True)


def post(url, params, tries=4, timeout=90):
    data = urllib.parse.urlencode(params).encode()
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers={
            'User-Agent': UA, 'Accept': 'application/json',
            'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            print('  Fehler:', str(e)[:160], flush=True)
            time.sleep(8 * (i + 1))
    return None


def sparql(q):
    r = post(WD, {'query': q, 'format': 'json'})
    return None if r is None else r['results']['bindings']


qid = lambda u: u.rsplit('/', 1)[1]


def subclasses(root):
    res = sparql('SELECT DISTINCT ?s WHERE { ?s wdt:P279* wd:%s }' % root)
    return None if res is None else {qid(b['s']['value']) for b in res}


# ---------------------------------------------------------------- Zustand laden
old = {}
if os.path.exists('topsights.json'):
    try:
        old = json.load(open('topsights.json', encoding='utf-8'))
    except Exception:
        old = {}
geo = old.get('geo') or {}          # qid -> [radius, anzahl]
if not geo:                          # Zählungen aus dem letzten Durchlauf übernehmen
    for it in old.get('items', []):
        t = set(it.get('types', []))
        r = 600 if t and t <= WIDE else 150
        if it.get('photos', -1) >= 0:
            geo[it['id']] = [r, it['photos']]

# ---------------------------------------------------------------- 1) Kandidaten
if old.get('config') == CONFIG and old.get('cand'):
    cand = old['cand']
    for c in cand.values():
        c['types'] = set(c['types'])
    say(f'Kandidaten aus Zwischenstand: {len(cand)}')
else:
    excl = set()
    for root, label in EXCLUDE.items():
        s = subclasses(root)
        if s is None:
            raise SystemExit(f'Ausschlussliste {label} nicht abrufbar')
        excl.update(s)
        say(f'Ausschluss {label}: {len(s)} Unterarten')
        time.sleep(1)
    cand, incl = {}, set()

    def add(b, label):
        i = qid(b['i']['value'])
        if i in BLOCK:
            return
        c = cand.setdefault(i, {'links': 0, 'vis': 0, 'co': b['co']['value'], 'types': set()})
        c['links'] = max(c['links'], int(b['s']['value']))
        c['types'].add(label)
        if 'v' in b:
            try:
                c['vis'] = max(c['vis'], int(float(b['v']['value'])))
            except ValueError:
                pass

    for cls, (label, minl) in CLASSES.items():
        t = time.time()
        sub = subclasses(cls)
        if sub is None:
            say(f'{cls} {label}: Unterarten FEHLGESCHLAGEN'); continue
        incl |= sub
        sub = sorted(sub - excl)
        rows = 0
        for k in range(0, len(sub), 250):
            vals = ' '.join('wd:' + s for s in sub[k:k + 250])
            q = ('SELECT ?i ?s ?v ?co WHERE { VALUES ?t { %s } ?i wdt:P31 ?t; wikibase:sitelinks ?s; wdt:P625 ?co. '
                 'FILTER(?s >= %d) FILTER NOT EXISTS { ?i wdt:P576 [] } OPTIONAL { ?i wdt:P1174 ?v } }'
                 ) % (vals, max(MIN_LINKS, minl))
            res = sparql(q)
            if res is None:
                say(f'  {label}: Teil {k} FEHLGESCHLAGEN'); continue
            rows += len(res)
            for b in res:
                add(b, label)
            time.sleep(0.5)
        say(f'{cls} {label}: {len(sub)} Unterarten, {rows} Zeilen, {time.time() - t:.0f} s')

    res = sparql('SELECT ?i ?s ?v ?co WHERE { ?i wdt:P1435 wd:Q9259; wikibase:sitelinks ?s; wdt:P625 ?co. '
                 'FILTER(?s >= %d) FILTER NOT EXISTS { ?i wdt:P576 [] } OPTIONAL { ?i wdt:P1174 ?v } }' % MIN_LINKS)
    for b in res or []:
        add(b, 'Welterbe')
    say(f'Welterbe: {len(res or [])} Zeilen')

    # Typen aller Kandidaten prüfen: Börsen, Universitäten, Freizeitparks, Zoos, Aquarien raus.
    # Städte, Regionen usw. raus: alles mit Einwohnerzahl (P1082) – Ruinenstädte wie Pompeji haben keine.
    ids, drop = list(cand), set()
    for k in range(0, len(ids), 300):
        vals = ' '.join('wd:' + i for i in ids[k:k + 300])
        for b in sparql('SELECT ?i ?t WHERE { VALUES ?i { %s } ?i wdt:P31 ?t }' % vals) or []:
            if qid(b['t']['value']) in excl:
                drop.add(qid(b['i']['value']))
        for b in sparql('SELECT DISTINCT ?i WHERE { VALUES ?i { %s } ?i wdt:P1082 [] }' % vals) or []:
            drop.add(qid(b['i']['value']))
        time.sleep(0.3)
    for i in drop:
        cand.pop(i, None)
    say(f'Ausgeschlossen (Stadt/Region/Börse/Uni/Freizeitpark/Zoo/Aquarium): {len(drop)}')
    say(f'Kandidaten: {len(cand)}')

# Bekannte Orte, die über keine Kategorie gefunden werden, direkt dazunehmen
extra = [i for i in CHECK if i not in cand and i not in BLOCK]
if extra:
    q = ('SELECT ?i ?s ?v ?co WHERE { VALUES ?i { %s } ?i wikibase:sitelinks ?s; wdt:P625 ?co. '
         'OPTIONAL { ?i wdt:P1174 ?v } }') % ' '.join('wd:' + i for i in extra)
    for b in sparql(q) or []:
        i = qid(b['i']['value'])
        c = cand.setdefault(i, {'links': int(b['s']['value']), 'vis': 0, 'co': b['co']['value'], 'types': {'Extra'}})
        if 'v' in b:
            try:
                c['vis'] = max(c['vis'], int(float(b['v']['value'])))
            except ValueError:
                pass

for i, name in CHECK.items():
    say(f'Prüfung {name}: ' + (', '.join(sorted(cand[i]['types'])) if i in cand else 'FEHLT'))


# ---------------------------------------------------------------- 2) Geosuche
def lonlat(co):
    a = co.replace('Point(', '').replace(')', '').split()
    return float(a[0]), float(a[1])


def radius(c):
    return 600 if c['types'] and c['types'] <= WIDE else 150  # nur wenn alle Typen weitläufig sind


def geocount(i):
    c = cand[i]
    if time.time() - T0 > BUDGET:
        return i, None
    try:
        lon, lat = lonlat(c['co'])
    except Exception:
        return i, [radius(c), 0]
    r = radius(c)
    res = post(CM, {'action': 'query', 'list': 'geosearch', 'gscoord': f'{lat}|{lon}', 'gsradius': r,
                    'gsnamespace': 6, 'gslimit': 500, 'format': 'json', 'formatversion': 2}, tries=3, timeout=40)
    if res is None:
        return i, None
    return i, [r, len(res.get('query', {}).get('geosearch', []))]


todo = [i for i in cand if not (i in geo and geo[i][0] == radius(cand[i]))]
todo.sort(key=lambda i: -cand[i]['links'])   # bekannteste zuerst
t, done = time.time(), 0
with ThreadPoolExecutor(5) as ex:
    for i, g in ex.map(geocount, todo):
        if g is not None:
            geo[i] = g
            done += 1
            if done % 2000 == 0:
                print('Geosuche', done, '/', len(todo), f'{time.time() - t:.0f} s', flush=True)
missing = sum(1 for i in cand if i not in geo or geo[i][0] != radius(cand[i]))
say(f'Geosuche: {done} neu in {time.time() - t:.0f} s, fehlen noch {missing} von {len(cand)}')


# ---------------------------------------------------------------- 3) Rangfolge
def score(c, n):
    s = math.log10(min(n, 500) + 10) + 0.8 * math.log10(max(c['links'], 1))
    if c['vis'] > 0:
        s += 0.3 * max(0.0, math.log10(c['vis']) - 6)
    return s


for i, c in cand.items():
    c['files'] = geo[i][1] if i in geo else -1
    c['score'] = score(c, c['files']) if c['files'] >= 0 else -1
ranked = sorted((i for i in cand if cand[i]['score'] >= 0), key=lambda i: cand[i]['score'], reverse=True)


def dist(a, b):
    r = math.pi / 180
    h = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


keep, grid, pos = [], {}, {}
for i in ranked:                     # Doppelte unter 300 m zusammenfassen
    try:
        p = lonlat(cand[i]['co'])
    except Exception:
        continue
    key = (round(p[0] * 50), round(p[1] * 50))
    near = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in grid.get((key[0] + dx, key[1] + dy), [])]
    if any(dist(p, pos[j]) < 0.3 for j in near):
        continue
    pos[i] = p
    grid.setdefault(key, []).append(i)
    keep.append(i)
    if len(keep) >= TOP:
        break

# ---------------------------------------------------------------- 4) Namen, Land, Welterbe
details = {}
for k in range(0, len(keep), 150):
    chunk = ' '.join('wd:' + i for i in keep[k:k + 150])
    q = ('SELECT ?i (SAMPLE(?de) AS ?d) (SAMPLE(?en) AS ?e) (SAMPLE(?cc) AS ?c) (MAX(?h) AS ?w) WHERE {'
         f' VALUES ?i {{ {chunk} }}'
         ' OPTIONAL { ?i rdfs:label ?de. FILTER(LANG(?de)="de") }'
         ' OPTIONAL { ?i rdfs:label ?en. FILTER(LANG(?en)="en") }'
         ' OPTIONAL { ?i wdt:P17/wdt:P297 ?cc }'
         ' BIND(IF(EXISTS { ?i wdt:P1435 wd:Q9259 }, 1, 0) AS ?h) } GROUP BY ?i')
    for b in sparql(q) or []:
        g = lambda k: b[k]['value'] if k in b else ''
        details[qid(b['i']['value'])] = {'de': g('d'), 'en': g('e'), 'cc': g('c'), 'w': g('w') == '1'}
    time.sleep(0.5)

out = []
for rank, i in enumerate(keep, 1):
    c, d = cand[i], details.get(i, {})
    out.append({'rank': rank, 'id': i, 'name': d.get('de') or d.get('en') or i, 'en': d.get('en', ''),
                'cc': d.get('cc', ''), 'lon': round(pos[i][0], 4), 'lat': round(pos[i][1], 4),
                'photos': c['files'], 'visitors': c['vis'], 'links': c['links'], 'score': round(c['score'], 3),
                'whs': d.get('w', False), 'types': sorted(c['types'])})

store = {i: {'links': c['links'], 'vis': c['vis'], 'co': c['co'], 'types': sorted(c['types'])} for i, c in cand.items()}
json.dump({'generated': time.strftime('%Y-%m-%d %H:%M'), 'method': 'commons-geosearch-v2', 'run': RUN,
           'complete': missing == 0, 'missing': missing, 'log': log, 'items': out,
           'config': CONFIG, 'cand': store, 'geo': geo},
          open('topsights.json', 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
print('fertig:', len(out), 'komplett' if missing == 0 else f'(fehlen {missing})')

# ---------------------------------------------------------------- 5) Kompakte Liste für die App (sights.txt)
# Eine Zeile je Ort, nach Rang: Wikidata-ID|Name|Land|Breite|Länge[|m für reine Museen]
APP_N = 2500
APP_DROP = {'Q131626', 'Q1131630', 'Q495405', 'Q1564943'}   # Smithsonian (Organisation), Schiffswracks
APP_NAME = {'Q172822': 'Hoover Dam'}
APP_PIN = {'Q44440': 46}   # Golden Gate Bridge: Kartenpunkt über dem Wasser, daher kaum Fotos im Umkreis
APP_ADD = [('Q41225', 'Big Ben', 'GB', 51.5007, -0.1246, 61)]  # fällt sonst mit dem Parlament zusammen
APP_CC = {'Londinium': 'GB', 'Lugdunum': 'FR', 'Mediolanum': 'IT', 'Batavia': 'ID', 'Smyrna': 'TR',
          'Abtei Bellapais': 'CY', 'Fondation Louis-Vuitton': 'FR'}
rows, pinned = [], {}
for it in out:
    if it['id'] in APP_DROP:
        continue
    name = APP_NAME.get(it['id']) or (it['name'] if it['name'] != it['id'] else '')
    if not name:
        continue
    cc = it['cc'] or ('NL' if 50.7 < it['lat'] < 53.7 and 3.3 < it['lon'] < 7.3 else APP_CC.get(name, ''))
    row = [it['id'], name.replace('|', '/').replace('\n', ' '), cc, round(it['lat'], 3), round(it['lon'], 3),
           it['types'] == ['Museum']]
    (pinned.__setitem__(it['id'], row) if it['id'] in APP_PIN else rows.append(row))
ids = {r[0] for r in rows} | set(pinned)
for q, n, cc, la, lo, pos in APP_ADD:
    if q not in ids:
        pinned[q] = [q, n, cc, la, lo, False]; APP_PIN[q] = pos
for q in sorted(pinned, key=lambda q: APP_PIN[q]):
    rows.insert(APP_PIN[q] - 1, pinned[q])
rows = rows[:APP_N]
with open('sights.txt', 'w', encoding='utf-8') as f:
    for r in rows:
        f.write('%s|%s|%s|%s|%s%s\n' % (r[0], r[1], r[2], r[3], r[4], '|m' if r[5] else ''))
print('sights.txt:', len(rows))
if os.environ.get('GITHUB_ACTIONS'):
    subprocess.run(['git', 'add', 'sights.txt'], check=False)
