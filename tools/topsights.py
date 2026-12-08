"""Erzeugt eine Rangliste bekannter Sehenswürdigkeiten.

Kandidaten kommen aus Wikidata (pro Kategorie einzeln abgefragt).
Rangfolge: Zahl der Fotos auf Wikimedia Commons, die in der Nähe des Ortes
aufgenommen wurden (Aufnahmeort, höchstens 500 je Ort). Bei Gleichstand
entscheiden die Zahl der Wikipedia-Sprachversionen und Besucherzahlen.
Ausgeschlossen: Orte ohne Koordinaten, nicht mehr existierende Orte (P576)
und eine kleine Sperrliste.
"""
import json, math, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

WD = 'https://query.wikidata.org/sparql'
CM = 'https://commons.wikimedia.org/w/api.php'
UA = 'GlobetickBot/1.2 (https://simkoh.github.io/globetick; github.com/SimKoh/globetick)'
TOP = 5000
MIN_LINKS = 12         # nur Einstiegsfilter, nicht mehr für die Rangfolge
CLASSES = {  # qid: (Bezeichnung, Mindestzahl Sprachversionen)
    'Q570116': ('Sehenswürdigkeit', 0), 'Q2319498': ('Wahrzeichen', 0), 'Q4989906': ('Denkmal', 0),
    'Q5003624': ('Gedenkstätte', 0), 'Q179700': ('Statue', 0), 'Q1779653': ('Kolossalstatue', 0),
    'Q33506': ('Museum', 0), 'Q207694': ('Kunstmuseum', 0), 'Q839954': ('Ausgrabungsstätte', 0),
    'Q1081138': ('Historische Stätte', 0), 'Q23413': ('Burg', 0), 'Q751876': ('Schloss', 0),
    'Q16560': ('Palast', 0), 'Q57821': ('Festung', 0), 'Q1785071': ('Fort', 0), 'Q12518': ('Turm', 0),
    'Q1440300': ('Aussichtsturm', 0), 'Q11303': ('Wolkenkratzer', 0), 'Q44539': ('Tempel', 0),
    'Q842402': ('Hindu-Tempel', 0), 'Q2977': ('Kathedrale', 0), 'Q163687': ('Basilika', 0),
    'Q16970': ('Kirche', 20), 'Q32815': ('Moschee', 0), 'Q44613': ('Kloster', 0), 'Q12280': ('Brücke', 0),
    'Q12323': ('Staudamm', 0), 'Q153562': ('Opernhaus', 0), 'Q483453': ('Brunnen', 0),
    'Q1107656': ('Garten', 0), 'Q22698': ('Park', 0), 'Q174782': ('Platz', 0),
    'Q15243209': ('Altstadtviertel', 0), 'Q8502': ('Berg', 25), 'Q8072': ('Vulkan', 0),
    'Q34038': ('Wasserfall', 0), 'Q150784': ('Schlucht', 0), 'Q35509': ('Höhle', 0),
    'Q35666': ('Gletscher', 0), 'Q40080': ('Strand', 0), 'Q37654': ('Markt', 0),
    'Q194195': ('Freizeitpark', 0), 'Q43501': ('Zoo', 0), 'Q2281788': ('Aquarium', 0),
}
BLOCK = set()  # Q-IDs, die von Hand ausgeschlossen werden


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
            print('  Fehler:', str(e)[:160])
            time.sleep(8 * (i + 1))
    return None


def sparql(q):
    r = post(WD, {'query': q, 'format': 'json'})
    return None if r is None else r['results']['bindings']


qid = lambda u: u.rsplit('/', 1)[1]
cand, log = {}, []

# 1) Kandidaten aus Wikidata
for cls, (label, minl) in CLASSES.items():
    q = ('SELECT ?i ?s ?cat ?v ?co WHERE { ?i wdt:P31 wd:%s; wikibase:sitelinks ?s; wdt:P625 ?co. '
         'FILTER(?s >= %d) FILTER NOT EXISTS { ?i wdt:P576 [] } '
         'OPTIONAL { ?i wdt:P373 ?cat } OPTIONAL { ?i wdt:P1174 ?v } }') % (cls, max(MIN_LINKS, minl))
    t = time.time()
    res = sparql(q)
    if res is None:
        log.append(f'{cls} {label}: FEHLGESCHLAGEN'); print(log[-1]); continue
    for b in res:
        i = qid(b['i']['value'])
        if i in BLOCK:
            continue
        c = cand.setdefault(i, {'links': 0, 'cat': '', 'vis': 0, 'co': b['co']['value'], 'types': set()})
        c['links'] = max(c['links'], int(b['s']['value']))
        c['types'].add(label)
        if 'cat' in b and not c['cat']:
            c['cat'] = b['cat']['value']
        if 'v' in b:
            try:
                c['vis'] = max(c['vis'], int(float(b['v']['value'])))
            except ValueError:
                pass
    log.append(f'{cls} {label}: {len(res)} Zeilen in {time.time() - t:.1f} s')
    print(log[-1])
    time.sleep(1)
print('Kandidaten:', len(cand))

# 2) Fotos mit Aufnahmeort in der Nähe zählen (Commons-Geosuche)
WIDE = {'Park', 'Ausgrabungsstätte', 'Berg', 'Vulkan', 'Wasserfall', 'Schlucht', 'Gletscher', 'Höhle', 'Strand',
        'Garten', 'Freizeitpark', 'Zoo', 'Staudamm', 'Altstadtviertel', 'Historische Stätte'}


def lonlat(co):
    a = co.replace('Point(', '').replace(')', '').split()
    return float(a[0]), float(a[1])


def geocount(i):
    c = cand[i]
    try:
        lon, lat = lonlat(c['co'])
    except Exception:
        return i, -1
    r = 600 if c['types'] & WIDE else 150
    res = post(CM, {'action': 'query', 'list': 'geosearch', 'gscoord': f'{lat}|{lon}', 'gsradius': r,
                    'gsnamespace': 6, 'gslimit': 500, 'format': 'json', 'formatversion': 2}, tries=3, timeout=40)
    if res is None:
        return i, -1
    return i, len(res.get('query', {}).get('geosearch', []))


t = time.time()
done = 0
with ThreadPoolExecutor(4) as ex:
    for i, n in ex.map(geocount, list(cand)):
        cand[i]['files'] = max(n, 0)
        done += 1
        if done % 2000 == 0:
            print('Geosuche', done, '/', len(cand), f'{time.time() - t:.0f} s')
log.append(f'Geosuche: {len(cand)} Orte in {time.time() - t:.0f} s')
print(log[-1])

# 3) Rangfolge: Fotos (gedeckelt bei 500), dann Sprachversionen und Besucher
for c in cand.values():
    c['score'] = (min(c['files'], 500), c['links'] + (math.log10(c['vis']) * 10 if c['vis'] > 0 else 0))

ranked = sorted(cand, key=lambda i: cand[i]['score'], reverse=True)


# 4) Doppelte zusammenfassen: unter 300 m Abstand (gleiche Fotos)
def ll(co):
    a = co.replace('Point(', '').replace(')', '').split()
    return float(a[0]), float(a[1])


def dist(a, b):
    r = math.pi / 180
    h = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


keep, grid = [], {}
for i in ranked:
    try:
        p = ll(cand[i]['co'])
    except Exception:
        continue
    key = (round(p[0] * 50), round(p[1] * 50))
    near = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in grid.get((key[0] + dx, key[1] + dy), [])]
    if any(dist(p, cand[j]['p']) < 0.3 for j in near):
        continue
    cand[i]['p'] = p
    grid.setdefault(key, []).append(i)
    keep.append(i)
    if len(keep) >= TOP:
        break

# 5) Namen, Land, Welterbe für die Endliste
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
    time.sleep(1)

out = []
for rank, i in enumerate(keep, 1):
    c, d = cand[i], details.get(i, {})
    out.append({'rank': rank, 'id': i, 'name': d.get('de') or d.get('en') or i, 'en': d.get('en', ''),
                'cc': d.get('cc', ''), 'lon': round(c['p'][0], 4), 'lat': round(c['p'][1], 4),
                'photos': c['files'], 'visitors': c['vis'], 'links': c['links'],
                'whs': d.get('w', False), 'types': sorted(c['types'])})

json.dump({'generated': time.strftime('%Y-%m-%d'), 'method': 'commons-geosearch', 'log': log, 'items': out},
          open('topsights.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
print('fertig:', len(out))
