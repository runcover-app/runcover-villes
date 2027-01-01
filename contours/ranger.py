# Passe 2 : le pays de chaque contour (celui qui contient son point intérieur), comme villes.py.
import pyarrow.parquet as pq, shapely, numpy as np, pickle, collections, json, re, os, glob, time
t0 = time.time()
SRC = 'SOURCE/'
conf = json.load(open('monde/pays.json'))
first = lambda v: v[0] if isinstance(v, (list, tuple)) and v else (v if isinstance(v, str) else None)
M, G2 = [], []
files = sorted(glob.glob('tmp/b*.pkl'))
for f in files:
    for (i, l, nm, fr, en, iso, wkb) in pickle.load(open(f, 'rb')):
        if l == 2:
            g = shapely.from_wkb(wkb)
            if not g.is_valid: g = shapely.make_valid(g)
            M.append((i, first(nm), first(fr), first(en), iso)); G2.append(shapely.simplify(g, 0.002, preserve_topology=True))
print('pays tracés', len(M), round(time.time() - t0), flush=True)
pk = pq.read_table(SRC + 'pays.parquet').to_pylist()
seen = {m[4] for m in M if m[4]}
codes = collections.defaultdict(lambda: collections.defaultdict(set))
for r in pk:
    c = r['iso']
    if c and re.fullmatch('[A-Z]{2}', c) and c not in seen: codes[c][int(r['niveau'])].add(r['id'])
sans = {c: set(l) for c, l in conf['provinces_sans_code'].items()}
own_tree = shapely.STRtree(G2); own_area = shapely.area(np.array(G2, dtype=object))
# Contours qui tiennent lieu de pays : premier niveau présent.
present = collections.defaultdict(set)
for f in files:
    for (i, l, *_r) in pickle.load(open(f, 'rb')): present[l].add(i)
stand = {}   # (id, niveau) -> iso
for c, d in codes.items():
    for l in sorted(d):
        mine = [i for i in d[l] if i in present[l]]
        if mine:
            for i in mine: stand[i, l] = c
            break
for c, l in sans.items():
    for i in l:
        for lvl in range(3, 8):
            if i in present[lvl]: stand[i, lvl] = c
print('pays sans contour', sorted(set(stand.values())), flush=True)
MORE, GM = [], []
out = collections.defaultdict(list)
todo = []
for f in files:
    for (i, l, nm, fr, en, iso, wkb) in pickle.load(open(f, 'rb')):
        if l == 2: continue
        g = shapely.from_wkb(wkb)
        if g is None or g.is_empty: continue
        if not g.is_valid: g = shapely.make_valid(g)
        rep = shapely.point_on_surface(g)
        km2 = shapely.area(g) * 111.32 * 110.57 * np.cos(np.radians(rep.y))
        if (i, l) in stand:
            MORE.append(stand[i, l]); GM.append(shapely.simplify(g, 0.002))
        todo.append((i, l, first(nm), first(fr), first(en), rep.x, rep.y, float(km2), f))
    print(f, len(todo), round(time.time() - t0), flush=True)
more_tree = shapely.STRtree(GM) if GM else None
pts = shapely.points([t[5] for t in todo], [t[6] for t in todo])
home = np.full(len(todo), '', dtype=object)
if more_tree is not None:
    a, b = more_tree.query(pts, predicate='intersects')
    ar = shapely.area(np.array(GM, dtype=object))
    for x, y in sorted(zip(a, b), key=lambda e: -ar[e[1]]): home[x] = MORE[y]
a, b = own_tree.query(pts, predicate='intersects')
for x, y in sorted(zip(a, b), key=lambda e: -own_area[e[1]]): home[x] = M[y][4] or ''
from babel import Locale
french = Locale('fr').territories
known = conf['pays']
cname = {}
for m in M:
    if m[4]: cname[m[4]] = known.get(m[4], {}).get('nom') or french.get(m[4]) or m[2] or m[1]
for c in set(stand.values()): cname.setdefault(c, known.get(c, {}).get('nom') or french.get(c) or c)
pickle.dump(dict(todo=todo, home=list(home), cname=cname), open('index.pkl', 'wb'), 4)
print('contours', len(todo), 'pays', len(set(home)), 'sans pays', int((home == '').sum()), round(time.time() - t0))
