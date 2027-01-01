# Contours des régions et des départements de chaque pays, tirés d'OpenStreetMap avec la règle de
# villes.py (parents) : la région est le plus grand territoire autour d'une ville, le département
# le suivant. Un fichier par pays : {name, regions:[{n,g,r}], zones:[{n,g,p,r}]}.
import shapely, numpy as np, pickle, collections, json, re, os, sys, glob, time, unicodedata, math
t0 = time.time()
conf = json.load(open('monde/pays.json')); known = conf['pays']
I = pickle.load(open('index.pkl', 'rb')); todo, home, cname = I['todo'], I['home'], I['cname']
slug = lambda s: re.sub(r'[^a-z0-9]+', '-', unicodedata.normalize('NFD', s).encode('ascii', 'ignore').decode().lower()).strip('-')
only = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None
by = collections.defaultdict(list)
for k, t in enumerate(todo):
    if home[k] and (not only or home[k] in only): by[home[k]].append(k)
need = collections.defaultdict(dict)   # fichier -> {(id, niveau): indice}
for c, ks in by.items():
    for k in ks: need[todo[k][8]][todo[k][0], todo[k][1]] = k
raw = {}
for f, want in need.items():
    for (i, l, nm, fr, en, iso, wkb) in pickle.load(open(f, 'rb')):
        if (i, l) in want: raw[want[i, l]] = wkb
print('lu', len(raw), round(time.time() - t0), flush=True)
ne = json.load(open('NATURAL_EARTH/ne_10m_admin_1_states_provinces.json'))['features']
NE = np.array([shapely.make_valid(shapely.geometry.shape(f['geometry'])) for f in ne if f['geometry']], dtype=object)
ne_tree = shapely.STRtree(NE)

def polys(g):
    if g is None or g.is_empty: return []
    if g.geom_type == 'Polygon': return [g]
    if g.geom_type in ('MultiPolygon', 'GeometryCollection'): return [p for x in g.geoms for p in polys(x)]
    return []
def poly(g):
    p = polys(g)
    return shapely.MultiPolygon(p) if len(p) != 1 else p[0]

def tiers(c, ks):
    lv = {k: todo[k][1] for k in ks}; km2 = {k: todo[k][7] for k in ks}
    pt = {k: shapely.Point(todo[k][5], todo[k][6]) for k in ks}
    def fill(levels, taken):   # ajoute, niveau après niveau, ce qui n'est pas déjà couvert
        for l in levels:
            cand = [k for k in ks if lv[k] == l and k not in taken]
            if not cand: continue
            if taken:
                tk = list(taken); tree = shapely.STRtree([G[k] for k in tk])
                a, b = tree.query([pt[k] for k in cand], predicate='intersects')   # le candidat est dans un pris
                inside = {cand[i] for i in a}
                a, b = shapely.STRtree([G[k] for k in cand]).query([pt[k] for k in tk], predicate='intersects')   # des pris sont dans le candidat
                cov = collections.defaultdict(float)
                for i, j in zip(a, b): cov[cand[j]] += km2[tk[i]]
                cand = [k for k in cand if k not in inside and cov[k] < .5 * km2[k]]
            taken.update(cand)
        return taken
    if c in known:
        dl, rl = known[c]['dept'], known[c]['region']
        # Le département est le plus fin des niveaux « département » ; à défaut, la région en tient lieu.
        D = fill(sorted(dl, reverse=True) + sorted((l for l in rl if l not in dl), reverse=True), set())
        R = {k for k in ks if lv[k] in rl and k not in D}
    else:
        here = sorted({l for l in lv.values() if l >= 4}) or sorted(set(lv.values()))
        if not here: return set(), set()
        R0 = {k for k in ks if lv[k] == here[0]}
        D = fill(here[1:], set())
        D = fill([here[0]], D)
        R = R0 - D
    # Une région ne vaut que si elle contient des départements.
    if R and D:
        rk = list(R); a, b = shapely.STRtree([G[k] for k in rk]).query([pt[k] for k in D], predicate='intersects')
        R = {rk[j] for j in b}
    else: R = set()
    return R, D

def groups(boxes):
    g = list(range(len(boxes)))
    def root(i):
        while g[i] != i: g[i] = g[g[i]]; i = g[i]
        return i
    for i in range(len(boxes)):
        for j in range(i):
            A, B = boxes[i], boxes[j]
            if max(A[0] - B[2], B[0] - A[2], 0) ** 2 + max(A[1] - B[3], B[1] - A[3], 0) ** 2 < 16: g[root(i)] = root(j)
    sz = collections.defaultdict(float)
    for i, b in enumerate(boxes): sz[root(i)] += (b[2] - b[0]) * (b[3] - b[1])
    order = sorted(sz, key=lambda r: -sz[r])
    return [order.index(root(i)) for i in range(len(boxes))]

os.makedirs('contours', exist_ok=True); bilan = {}
for c in sorted(by):
    ks = [k for k in by[c] if k in raw]
    G = {}
    for k in ks:
        g = shapely.from_wkb(raw[k])
        if not g.is_valid: g = shapely.make_valid(g)
        g = poly(g)
        if not g.is_empty: G[k] = g
    ks = list(G)
    R, D = tiers(c, ks)
    if not D: bilan[c] = [cname.get(c, c), 0, 0, 0]; continue
    D, R = sorted(D), sorted(R)
    b = shapely.bounds(shapely.GeometryCollection([G[k] for k in D]))
    km = max((b[2] - b[0]) * math.cos(math.radians((b[1] + b[3]) / 2)), b[3] - b[1]) * 111
    med = float(np.median([todo[k][7] for k in D])) ** .5
    tol = max(15, min(km * 1000 / 600, med * 1000 * .03)) / 111000
    arr = np.array([G[k] for k in D], dtype=object)
    raw_land = NE[ne_tree.query(shapely.box(*b), predicate='intersects')]
    raw_land = shapely.buffer(shapely.union_all(raw_land), .02) if len(raw_land) else None
    # Un fichier reste léger : au-delà de 35 000 points, on simplifie davantage.
    for _ in range(7):
        try:
            S = shapely.coverage_simplify(arr, tol)
        except Exception as e:
            print(c, 'simplification simple', str(e)[:80]); S = shapely.simplify(arr, tol, preserve_topology=True)
        S = [poly(shapely.make_valid(s)) for s in S]
        # La mer : on coupe au trait de côte les zones qui débordent nettement sur l'eau, sauf là
        # où il n'y a pas de terre connue (petites îles).
        land = shapely.simplify(raw_land, tol) if raw_land is not None else None
        def shore(s):
            if land is None: return s
            x = poly(shapely.intersection(s, land)); part = shapely.area(x) / max(shapely.area(s), 1e-12)
            return x if .2 < part < .97 else s
        S = [shore(s) for s in S]
        if sum(shapely.get_num_coordinates(s) for s in S) <= 35000: break
        tol *= 1.5
    p = [-1] * len(D)
    if R:
        a, bb = shapely.STRtree([G[k] for k in R]).query([shapely.Point(todo[k][5], todo[k][6]) for k in D], predicate='intersects')
        for i, j in sorted(zip(a, bb), key=lambda e: -todo[R[e[1]]][7]): p[i] = int(j)
    RS = []
    for j, k in enumerate(R):
        kids = [S[i] for i in range(len(D)) if p[i] == j]
        got = sum(todo[D[i]][7] for i in range(len(D)) if p[i] == j)
        if kids and got > .9 * todo[k][7]: RS.append(poly(shapely.union_all(kids)))
        else: RS.append(shore(poly(shapely.make_valid(shapely.simplify(G[k], tol, preserve_topology=True)))))
    small = (tol * 3) ** 2
    parts = []   # (étage, indice, polygone)
    for tier, shapes in (('z', S), ('r', RS)):
        for i, s in enumerate(shapes):
            ps = sorted(polys(s), key=lambda q: -q.area)
            parts += [(tier, i, q) for n, q in enumerate(ps) if n == 0 or q.area >= small]
    gs = groups([q.bounds for _, _, q in parts])
    dec = 3 if km > 60 else 4
    label = lambda k: todo[k][3] or todo[k][4] or todo[k][2] or ''
    Z, RG = {}, {}
    for (tier, i, q), g in zip(parts, gs):
        ring = [[round(y, dec), round(x, dec)] for x, y in q.exterior.coords]
        ring = [v for n, v in enumerate(ring) if n == 0 or v != ring[n - 1]]
        if len(ring) < 4: continue
        if tier == 'z': Z.setdefault((i, g), dict(n=label(D[i]), g=g, p=p[i], r=[]))['r'].append(ring)
        else: RG.setdefault((i, g), dict(n=label(R[i]), g=g, i=i, r=[]))['r'].append(ring)
    regions = list(RG.values())
    # « p » désigne la région par son rang dans le fichier : le premier morceau de la région.
    rank = {}
    for n, r in enumerate(regions): rank.setdefault(r.pop('i'), n)
    zones = [dict(z, p=rank.get(z['p'], -1)) for z in Z.values()]
    name = cname.get(c, c)
    json.dump(dict(name=name, regions=regions, zones=zones), open(f'contours/{slug(name)}.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    bilan[c] = [name, len(R), len(D), os.path.getsize(f'contours/{slug(name)}.json'), sorted(collections.Counter(todo[k][1] for k in R).items()), sorted(collections.Counter(todo[k][1] for k in D).items())]
    print(c, bilan[c], round(time.time() - t0), flush=True)
json.dump(bilan, open('bilan.json' if not only else 'bilan-essai.json', 'w'), ensure_ascii=False)
