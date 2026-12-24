"""Mesure, sans rien changer : que donnerait la règle « une route nationale compte si on peut y marcher »
dans les villes déjà ouvertes, et dans quelques grandes villes du monde ? Et combien pèsent les passages souterrains ?"""
import collections, json, math, os, sys, time, traceback, urllib.request
import duckdb, numpy as np, shapely
SRC = 'https://data.openstreetmap.us/layercake/'
UA = 'runcover-villes/1.0 (+https://github.com/runcover-app/runcover-villes; supportruncover@gmail.com)'
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
db = duckdb.connect()
for e in ('spatial', 'httpfs'): db.execute(f'INSTALL {e}; LOAD {e};')
db.execute('SET http_retries = 8')
get = lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': UA})).read()
COLS = [r[0] for r in db.execute(f"DESCRIBE SELECT * FROM '{SRC}highways.parquet'").fetchall()]
SIDE = '(' + ' OR '.join(f"""coalesce("{c}", '') IN ('both', 'left', 'right', 'yes', 'separate')""" for c in COLS if c.startswith('sidewalk')) + ')'
Q = f"""SELECT CASE WHEN highway LIKE 'trunk%' THEN 'nationale' ELSE 'pieton' END, {SIDE}, coalesce(foot, ''), coalesce(sidewalk, ''), coalesce(maxspeed, ''),
    coalesce(layer, ''), coalesce(covered, ''), name, id, ST_AsWKB(geometry)
  FROM '{SRC}highways.parquet' WHERE type = 'way' AND geometry IS NOT NULL AND bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?
    AND coalesce(access, '') NOT IN ('private', 'no') AND coalesce(foot, '') NOT IN ('private', 'no') AND coalesce(tunnel, '') NOT IN ('yes', 'building_passage')
    AND (highway IN ('trunk', 'trunk_link') OR (highway IN ('footway', 'steps', 'pedestrian', 'path') AND coalesce(footway, '') NOT IN ('sidewalk', 'crossing')
         AND (layer LIKE '-%' OR covered IS NOT NULL)))"""
def mesure(shape):
    a, b, c, d = shape.bounds; la = shape.centroid.y
    k = np.array([111320 * math.cos(math.radians(la)), 111130])
    flat = shapely.transform(shape, lambda v: v * k); shapely.prepare(flat)
    r = collections.Counter(); noms = collections.Counter()
    for kind, side, foot, sw, speed, layer, cov, name, i, g in db.execute(Q, [c, a, d, b]).fetchall():
        x = shapely.from_wkb(bytes(g))
        if shapely.get_type_id(x) != 1: continue
        n = shapely.intersection(shapely.transform(x, lambda v: v * k), flat).length / 1000
        if not n: continue
        if kind == 'nationale':
            ok = side or foot in ('yes', 'designated', 'permissive')
            r['nationale'] += n; r['avec_trottoir_ou_pied'] += n if ok else 0
            r['trottoir_refuse'] += n if sw in ('no', 'none') and not ok else 0
            r['non_renseigne'] += n if not ok and sw not in ('no', 'none') else 0
            if ok and name: noms[name] += n
        else:
            r['souterrain'] += n if layer.startswith('-') else 0
            r['couvert'] += n if cov == 'yes' else 0
    return {**{a: round(b, 2) for a, b in r.items()}, 'noms': [[a, round(b, 2)] for a, b in noms.most_common(12)]}
log = {'colonnes': COLS}
def main():
    cities = json.loads(get('https://github.com/runcover-app/runcover-villes/releases/download/v2/manifest.json'))['cities']
    out = []
    for c in cities:
        try:
            if c['code'][0].isdigit() or c['code'][:2] in ('2A', '2B'):
                s = shapely.from_geojson(get(f"https://geo.api.gouv.fr/communes/{c['code']}?format=geojson&geometry=contour"))
                s = shapely.get_geometry(s, 0) if shapely.get_type_id(s) == 7 else s
            else:
                s = shapely.from_wkb(bytes(db.execute(f"SELECT ST_AsWKB(geometry) FROM '{SRC}boundaries.parquet' WHERE type = 'relation' AND id = ?", [int(c['code'][2:])]).fetchone()[0]))
            out.append([c['code'], c['name'], round(c['total_mm'] / 1e6, 1), mesure(s)])
        except Exception as e:
            out.append([c['code'], c['name'], None, str(e)[:200]])
    json.dump(out, open(f'{OUT}/ouvertes.json', 'w'), ensure_ascii=False)
    out = []
    for n, la, lo in [['Tokyo', 35.685, 139.76], ['Osaka', 34.69, 135.5], ['Le Caire', 30.048, 31.24], ['São Paulo', -23.55, -46.633], ['Mumbai', 19.03, 72.86], ['Bangkok', 13.75, 100.51],
                      ['Istanbul', 41.02, 28.97], ['Casablanca', 33.58, -7.61], ['Alger', 36.75, 3.05], ['Londres', 51.51, -.12], ['New York', 40.74, -73.99], ['Mexico', 19.43, -99.13], ['Lagos', 6.5, 3.37],
                      ['Berlin', 52.52, 13.4], ['Madrid', 40.42, -3.7], ['Séoul', 37.56, 126.98], ['Moscou', 55.75, 37.62], ['Jakarta', -6.2, 106.83], ['Nairobi', -1.286, 36.817], ['Lima', -12.05, -77.04]]:
        out.append([n, mesure(shapely.box(lo - .06, la - .05, lo + .06, la + .05))])
        json.dump(out, open(f'{OUT}/monde.json', 'w'), ensure_ascii=False)
t = time.time()
try: main()
except Exception: log['erreur'] = traceback.format_exc()[-2000:]
log['s'] = round(time.time() - t)
json.dump(log, open(f'{OUT}/journal.json', 'w'))
