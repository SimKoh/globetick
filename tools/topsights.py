"""Erzeugt eine Rangliste bekannter Sehenswürdigkeiten aus Wikidata.

Rang = Zahl der Wikipedia-Sprachversionen (Sitelinks). Die Abfrage läuft pro
Kategorie einzeln, damit keine das Zeitlimit des Abfragedienstes reißt.
"""
import json, time, urllib.parse, urllib.request

EP = 'https://query.wikidata.org/sparql'
UA = 'GlobetickBot/1.0 (https://simkoh.github.io/globetick; github.com/SimKoh/globetick)'
MIN_LINKS = 20
TOP = 5000

CLASSES = {
    'Q570116': 'Sehenswürdigkeit', 'Q1200957': 'Reiseziel', 'Q2319498': 'Wahrzeichen',
    'Q4989906': 'Denkmal', 'Q5003624': 'Gedenkstätte', 'Q179700': 'Statue', 'Q1779653': 'Kolossalstatue',
    'Q33506': 'Museum', 'Q207694': 'Kunstmuseum', 'Q839954': 'Ausgrabungsstätte', 'Q1081138': 'Historische Stätte',
    'Q23413': 'Burg', 'Q751876': 'Schloss', 'Q16560': 'Palast', 'Q57821': 'Festung', 'Q1785071': 'Fort',
    'Q12518': 'Turm', 'Q1440300': 'Aussichtsturm', 'Q11303': 'Wolkenkratzer',
    'Q44539': 'Tempel', 'Q842402': 'Hindu-Tempel', 'Q2977': 'Kathedrale', 'Q163687': 'Basilika',
    'Q16970': 'Kirche', 'Q32815': 'Moschee', 'Q44613': 'Kloster',
    'Q12280': 'Brücke', 'Q12323': 'Staudamm', 'Q153562': 'Opernhaus', 'Q483453': 'Brunnen',
    'Q1107656': 'Garten', 'Q22698': 'Park', 'Q174782': 'Platz', 'Q15243209': 'Altstadtviertel',
    'Q8502': 'Berg', 'Q8072': 'Vulkan', 'Q34038': 'Wasserfall', 'Q150784': 'Schlucht',
    'Q35509': 'Höhle', 'Q35666': 'Gletscher', 'Q54831': 'Amphitheater',
}


def sparql(q, tries=3):
    data = urllib.parse.urlencode({'query': q}).encode()
    for i in range(tries):
        req = urllib.request.Request(EP, data=data, headers={
            'User-Agent': UA, 'Accept': 'application/sparql-results+json',
            'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)['results']['bindings']
        except Exception as e:  # Zeitlimit oder Überlastung: kurz warten, neu versuchen
            print('  Fehler:', str(e)[:200])
            time.sleep(10 * (i + 1))
    return None


links, types, log = {}, {}, []
for qid, label in CLASSES.items():
    q = f'SELECT ?i ?s WHERE {{ ?i wdt:P31 wd:{qid}; wikibase:sitelinks ?s. FILTER(?s >= {MIN_LINKS}) }}'
    t = time.time()
    res = sparql(q)
    if res is None:
        log.append(f'{qid} {label}: FEHLGESCHLAGEN')
        print(log[-1])
        continue
    for b in res:
        i = b['i']['value'].rsplit('/', 1)[1]
        links[i] = max(links.get(i, 0), int(b['s']['value']))
        types.setdefault(i, set()).add(label)
    log.append(f'{qid} {label}: {len(res)} Treffer in {time.time() - t:.1f} s')
    print(log[-1])
    time.sleep(1)

top = sorted(links, key=lambda i: -links[i])[:TOP]
print('Kandidaten gesamt:', len(links), '| Top:', len(top))

details = {}
for k in range(0, len(top), 150):
    chunk = ' '.join('wd:' + i for i in top[k:k + 150])
    q = ('SELECT ?i (SAMPLE(?de) AS ?d) (SAMPLE(?en) AS ?e) (SAMPLE(?cc) AS ?c) (SAMPLE(?co) AS ?p) (MAX(?h) AS ?w) WHERE {'
         f' VALUES ?i {{ {chunk} }}'
         ' OPTIONAL { ?i rdfs:label ?de. FILTER(LANG(?de)="de") }'
         ' OPTIONAL { ?i rdfs:label ?en. FILTER(LANG(?en)="en") }'
         ' OPTIONAL { ?i wdt:P17/wdt:P297 ?cc }'
         ' OPTIONAL { ?i wdt:P625 ?co }'
         ' BIND(IF(EXISTS { ?i wdt:P1435 wd:Q9259 }, 1, 0) AS ?h) } GROUP BY ?i')
    res = sparql(q) or []
    for b in res:
        i = b['i']['value'].rsplit('/', 1)[1]
        g = lambda k: b[k]['value'] if k in b else ''
        details[i] = {'de': g('d'), 'en': g('e'), 'cc': g('c'), 'p': g('p'), 'w': g('w') == '1'}
    print('Details', k + len(res), '/', len(top))
    time.sleep(1)

out = []
for rank, i in enumerate(top, 1):
    d = details.get(i, {})
    out.append({'rank': rank, 'id': i, 'name': d.get('de') or d.get('en') or i, 'en': d.get('en', ''),
                'cc': d.get('cc', ''), 'coord': d.get('p', ''), 'links': links[i],
                'whs': d.get('w', False), 'types': sorted(types[i])})

json.dump({'generated': time.strftime('%Y-%m-%d'), 'log': log, 'items': out},
          open('topsights.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
print('fertig:', len(out))
