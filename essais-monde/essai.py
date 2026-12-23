"""Essai « monde entier », 2e partie : une règle unique pour trouver la ville, partout.
Une ville = le plus petit territoire administratif (8 km² au moins) qui porte le nom, ou l'identifiant
Wikidata, d'une ville réelle située dedans. Le niveau le plus fréquent parmi ces villes devient le niveau
communal du pays et couvre le reste. Aucun pays ni aucune ville n'est nommé ici."""
import collections, json, os, re, shutil, sys, time, traceback, unicodedata, urllib.request
import duckdb, numpy as np, shapely

SRC = 'https://data.openstreetmap.us/layercake/'
UA = 'runcover-villes/1.0 (+https://github.com/runcover-app/runcover-villes; supportruncover@gmail.com)'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
MIN_KM2, MAX_KM2 = 8, 12000
log = {}
t0 = time.time()

def say(k):
    log[k] = round(time.time() - t0, 1)
    print(k, log[k], flush=True)

def save(name, data):
    with open(f'{OUT}/{name}', 'w') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))

def norm(s):
    s = unicodedata.normalize('NFKD', s or '').lower()
    return re.sub(r'[\W_]+', ' ', ''.join(c for c in s if not unicodedata.combining(c))).strip()

def main():
    for name in ('boundaries.parquet', 'settlements.parquet'):
        ask = urllib.request.Request(SRC + name, headers={'User-Agent': UA})
        with urllib.request.urlopen(ask) as res, open(name, 'wb') as f:
            shutil.copyfileobj(res, f, 1 << 20)
    say('lecture')
    db = duckdb.connect()
    db.execute('INSTALL spatial; LOAD spatial;')
    cur = db.execute("""SELECT id, try_cast(admin_level AS INT), name[1], names['fr'][1], names['en'][1], wikidata, "ISO3166-1:alpha2",
        ST_AsWKB(ST_SimplifyPreserveTopology(geometry, 0.0004)) FROM 'boundaries.parquet'
      WHERE type = 'relation' AND boundary = 'administrative' AND geometry IS NOT NULL AND try_cast(admin_level AS INT) BETWEEN 2 AND 10""")
    ids, lv, names, wd, iso, geo = [], [], [], [], [], []
    while rows := cur.fetchmany(20000):
        g = shapely.from_wkb([bytes(r[7]) for r in rows])
        for r, x in zip(rows, g):
            if x is None or x.is_empty:
                continue
            ids.append(r[0]); lv.append(r[1]); names.append((r[2], r[3], r[4])); wd.append(r[5]); iso.append(r[6]); geo.append(x)
    geo = np.array(geo, dtype=object); lv = np.array(lv); n = len(ids)
    bad = ~shapely.is_valid(geo)
    geo[bad] = shapely.make_valid(geo[bad])
    say('contours')
    rep = shapely.point_on_surface(geo)
    km2 = shapely.area(geo) * 111.32 * 110.57 * np.cos(np.radians(shapely.get_y(rep)))
    # Pays de chaque territoire.
    land = np.array([i for i in range(n) if lv[i] == 2 and iso[i]])
    country = np.full(n, '', dtype=object)
    lt = shapely.STRtree(geo[land])
    a, b = lt.query(rep, predicate='intersects')
    for i, j in sorted(zip(a, b), key=lambda e: -km2[land[e[1]]]):
        country[i] = iso[land[j]]
    say('pays')
    use = np.array([i for i in range(n) if lv[i] >= 3 and km2[i] <= 60000])
    tree = shapely.STRtree(geo[use])
    nodes = db.execute("""SELECT place, name, names['fr'], names['en'], wikidata, coalesce(population, 0)::BIGINT, ST_X(geometry), ST_Y(geometry)
      FROM 'settlements.parquet' WHERE type = 'node' AND place IN ('city', 'town', 'municipality') AND geometry IS NOT NULL""").fetchall()
    npts = shapely.points([(r[6], r[7]) for r in nodes])
    q, hits = tree.query(npts, predicate='intersects')
    inside = collections.defaultdict(list)
    for i, j in zip(q, hits):
        inside[i].append(use[j])
    say('lieux')
    nn = [set(filter(None, (norm(x) for x in t))) for t in names]
    def same(area, node, mine):
        """2 : même nom ou même Wikidata ; 1 : le nom de la ville est un mot entier du territoire ; 0 : non."""
        if (node[4] and wd[area] == node[4]) or mine & nn[area]:
            return 2
        return int(any(len(m) >= 3 and re.search(rf'(^| ){re.escape(m)}( |$)', x) for m in mine for x in nn[area]))
    # Territoires candidats de chaque ville. « Ward 115 de X », « Zone 5 de X » : trois voisins ou plus
    # du même niveau portent le nom de la ville, ce sont ses morceaux et non la ville.
    cands = {}
    for i, node in enumerate(nodes):
        mine = set(filter(None, (norm(x) for x in node[1:4])))
        c = [(x, same(x, node, mine)) for x in inside[i]]
        c = [(x, k) for x, k in c if k]
        if any(k == 1 for _, k in c):
            around = tree.query(shapely.box(node[6] - .5, node[7] - .5, node[6] + .5, node[7] + .5))
            near = collections.Counter(int(lv[use[a]]) for a in around if same(use[a], node, mine))
            c = [(x, k) for x, k in c if k == 2 or near[int(lv[x])] < 3]
        if c:
            cands[i] = sorted((x for x, _ in c), key=lambda x: km2[x])
    say('candidats')
    points = json.load(open(os.path.join(os.path.dirname(__file__), 'points.json')))
    pp = shapely.points([(p[5], p[4]) for p in points])
    inall = collections.defaultdict(list)
    for i, j in zip(*tree.query(pp, predicate='intersects')):
        inall[i].append(use[j])
    median = {}
    for x in use:
        median.setdefault((country[x], int(lv[x])), []).append(km2[x])
    median = {k: float(np.median(v)) for k, v in median.items()}
    info = lambda x: [ids[x], int(lv[x]), names[x][1] or names[x][0], round(float(km2[x]), 1)]
    people = lambda node: node[5] or (100000 if node[0] == 'city' else 5000)
    for limit in (0, 600, 1600, 2700, 4500):
        pick = {}
        for i, c in cands.items():
            fit = [x for x in c if MIN_KM2 <= km2[x] <= limit]
            big = [x for x in c if MIN_KM2 <= km2[x] <= MAX_KM2]
            best = fit[-1] if fit else big[0] if big else c[-1] if km2[c[-1]] < MIN_KM2 else None
            if best is not None:
                pick[best] = max(pick.get(best, 0), people(nodes[i]))
        # L'une dans l'autre : la grande est la ville si les autres n'y pèsent qu'un tiers, sinon c'est une province.
        chosen = np.array(sorted(pick, key=lambda x: -km2[x]))
        ct = shapely.STRtree(geo[chosen])
        a, b = ct.query(rep[chosen], predicate='intersects')
        inner = collections.defaultdict(list)
        for i, j in zip(a, b):
            if i != j and km2[chosen[i]] < km2[chosen[j]]:
                inner[j].append(i)
        gone = set()
        for j in range(len(chosen)):
            if j in gone or not inner[j]:
                continue
            rest = [i for i in inner[j] if i not in gone]
            if sum(pick[chosen[i]] for i in rest) <= pick[chosen[j]] / 3:
                gone.update(rest)
            else:
                gone.add(j)
        chosen = np.array([x for j, x in enumerate(chosen) if j not in gone])
        level = {}
        for c in set(country[chosen]):
            level[c] = [e for e in collections.Counter(int(lv[x]) for x in chosen if country[x] == c).most_common() if median.get((c, e[0]), 0) >= MIN_KM2]
        ct = shapely.STRtree(geo[chosen])
        incity = collections.defaultdict(list)
        for i, j in zip(*ct.query(pp, predicate='intersects')):
            incity[i].append(chosen[j])
        out = []
        for i, p in enumerate(points):
            lvls = [l for l, _ in level.get(p[1], [])]
            at = [x for x in inall[i] if lvls and lv[x] == lvls[0]]
            up = [x for x in inall[i] if (not lvls or lv[x] < lvls[0]) and km2[x] >= MIN_KM2]
            if incity[i]:
                x = min(incity[i], key=lambda x: km2[x]); how = 'ville'
            elif at:
                x = at[0]; how = 'niveau'
            elif up:
                x = min(up, key=lambda x: km2[x]); how = 'reste'
            elif inall[i]:
                x = max(inall[i], key=lambda x: km2[x]); how = 'fin'
            else:
                out.append([p[0], None, None]); continue
            out.append([p[0], how, info(x)])
        save(f'villes-{limit}.json', out)
        save(f'niveaux-{limit}.json', level)
        log[f'villes_{limit}'] = len(chosen)
        say(f'regle_{limit}')
    log['nb_territoires'] = n; log['nb_lieux'] = len(nodes)
    say('fin')

try:
    main()
except Exception:
    log['erreur'] = traceback.format_exc()[-2500:]
    print(traceback.format_exc())
save('journal.json', log)
