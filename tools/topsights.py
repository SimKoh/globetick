"""Erzeugt eine Rangliste bekannter Sehenswürdigkeiten.

Kandidaten kommen aus Wikidata (pro Kategorie einzeln abgefragt).
Rangfolge: Zahl der Fotos auf Wikimedia Commons (Kategorie des Ortes plus
direkte Unterkategorien), ergänzt um Besucherzahlen pro Jahr aus Wikidata.
Ausgeschlossen: Orte ohne Koordinaten, nicht mehr existierende Orte (P576)
und eine kleine Sperrliste.
"""
import json, math, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

WD = 'https://query.wikidata.org/sparql'
CM = 'https://commons.wikimedia.org/w/api.php'
UA = 'GlobetickBot/1.1 (https://simkoh.github.io/globetick; github.com/SimKoh/globetick)'
TOP = 5000
EXPAND = 9000          # so viele Kandidaten bekommen auch ihre Unterkategorien gezählt
MIN_LINKS = 8          # nur Einstiegsfilter, nicht mehr für die Rangfolge
CLASSES = {  # qid: (Bezeichnung, Mindestzahl Sprachversionen)
    'Q570116': ('Sehenswürdigkeit', 0), 'Q2319498': ('Wahrzeichen', 0), 'Q4989906': ('Denkmal', 0),
    'Q5003624': ('Gedenkstätte', 0), 'Q179700': ('Statue', 0), 'Q1779653': ('Kolossalstatue', 0),
    'Q33506': ('Museum', 0), 'Q207694': ('Kunstmuseum', 0), 'Q839954': ('Ausgrabungsstätte', 0),
    'Q1081138': ('Historische Stätte', 0), 'Q23413': ('Burg', 0), 'Q751876': ('Schloss', 0),
    'Q16560': ('Palast', 0), 'Q57821': ('Festung', 0), 'Q1785071': ('Fort', 0), 'Q12518': ('Turm', 0),
    'Q1440300': ('Aussichtsturm', 0), 'Q11303': ('Wolkenkratzer', 0), 'Q44539': ('Tempel', 0),
    'Q842402': ('Hindu-Tempel', 0), 'Q2977': ('Kathedrale', 0), 'Q163687': ('Basilika', 0),
    'Q16970': ('Kirche', 15), 'Q32815': ('Moschee', 0), 'Q44613': ('Kloster', 0), 'Q12280': ('Brücke', 0),
    'Q12323': ('Staudamm', 0), 'Q153562': ('Opernhaus', 0), 'Q483453': ('Brunnen', 0),
    'Q1107656': ('Garten', 0), 'Q22698': ('Park', 0), 'Q174782': ('Platz', 0),
    'Q15243209': ('Altstadtviertel', 0), 'Q8502': ('Berg', 25), 'Q8072': ('Vulkan', 0),
    'Q34038': ('Wasserfall', 0), 'Q150784': ('Schlucht', 0), 'Q35509': ('Höhle', 0),
    'Q35666': ('Gletscher', 0), 'Q40080': ('Strand', 0), 'Q1497375': ('Basar', 0), 'Q37654': ('Markt', 0),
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

# 2) Fotos auf Commons: direkte Dateien und Zahl der Unterkategorien
def catinfo(titles):
    out = {}
    for k in range(0, len(titles), 50):
        r = post(CM, {'action': 'query', 'prop': 'categoryinfo', 'format': 'json', 'formatversion': 2,
                      'titles': '|'.join('Category:' + t for t in titles[k:k + 50])})
        for p in ((r or {}).get('query') or {}).get('pages', []):
            ci = p.get('categoryinfo') or {}
            out[p['title'][9:]] = (ci.get('files', 0), ci.get('subcats', 0))
    return out


cats = sorted({c['cat'] for c in cand.values() if c['cat']})
chunks = [cats[k:k + 500] for k in range(0, len(cats), 500)]
info = {}
with ThreadPoolExecutor(4) as ex:
    for part in ex.map(catinfo, chunks):
        info.update(part)
# Normalisierte Titel (Leerzeichen statt Unterstrich) abgleichen
norm = lambda t: t.replace('_', ' ').strip()
for c in cand.values():
    f, s = info.get(norm(c['cat']), (0, 0)) if c['cat'] else (0, 0)
    c['files0'], c['subs'] = f, s
print('Kategorien gezählt:', len(info))

# 3) Für die aussichtsreichsten Kandidaten auch die direkten Unterkategorien zählen
pre = sorted((i for i in cand if cand[i]['cat']), key=lambda i: -(cand[i]['files0'] + 40 * cand[i]['subs']))[:EXPAND]


def subcats(cat):
    names, cont = [], {}
    for _ in range(4):
        r = post(CM, {'action': 'query', 'list': 'categorymembers', 'cmtype': 'subcat', 'cmlimit': 500,
                      'cmtitle': 'Category:' + cat, 'format': 'json', 'formatversion': 2, **cont})
        if not r:
            break
        names += [m['title'][9:] for m in r.get('query', {}).get('categorymembers', [])]
        if 'continue' not in r:
            break
        cont = r['continue']
    return cat, names


todo = [norm(cand[i]['cat']) for i in pre if cand[i]['subs']]
subs = {}
with ThreadPoolExecutor(4) as ex:
    for cat, names in ex.map(subcats, todo):
        subs[cat] = names
allsub = sorted({n for v in subs.values() for n in v} - set(info))
print('Unterkategorien:', len(allsub))
with ThreadPoolExecutor(4) as ex:
    for part in ex.map(catinfo, [allsub[k:k + 500] for k in range(0, len(allsub), 500)]):
        info.update(part)
for i in pre:
    c = cand[i]
    c['files'] = c['files0'] + sum(info.get(n, (0, 0))[0] for n in subs.get(norm(c['cat']), []))
for c in cand.values():
    c.setdefault('files', c['files0'])

# 4) Punktzahl: Fotos, dazu ein Bonus für hohe Besucherzahlen
for c in cand.values():
    bonus = max(0.0, math.log10(c['vis']) - 5) * 0.6 if c['vis'] >= 100000 else 0.0
    c['score'] = math.log10(c['files'] + 10) + bonus

ranked = sorted(cand, key=lambda i: -cand[i]['score'])


# 5) Doppelte zusammenfassen: unter 1 km Abstand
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
    if any(dist(p, cand[j]['p']) < 1 for j in near):
        continue
    cand[i]['p'] = p
    grid.setdefault(key, []).append(i)
    keep.append(i)
    if len(keep) >= TOP:
        break

# 6) Namen, Land, Welterbe für die Endliste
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

json.dump({'generated': time.strftime('%Y-%m-%d'), 'method': 'commons-photos+visitors', 'log': log, 'items': out},
          open('topsights.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
print('fertig:', len(out))
