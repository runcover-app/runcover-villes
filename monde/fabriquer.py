"""Fabrique la copie mondiale des rues et chemins de Runcover, rangée en carrés, à partir des données
OpenStreetMap publiées par OpenStreetMap US (Layercake). Mêmes règles de choix des rues que l'app.
  python fabriquer.py plan          -> liste des lots de régions
  python fabriquer.py lot "3 5 …"   -> fabrique et publie ces régions (z5 : x*32+y)
  python fabriquer.py paris         -> contrôle : Paris et Charenton comparés aux fichiers en service
  python fabriquer.py contours      -> copie des contours et des lieux habités
  python fabriquer.py fin           -> bilan"""
import collections, ctypes, glob, gzip, json, math, os, struct, subprocess, sys, time, traceback, urllib.request
import duckdb, numpy as np, shapely

SRC = os.environ.get('SOURCE', 'https://data.openstreetmap.us/layercake/')
TAG = os.environ.get('PUBLICATION', 'monde-1')
HERE = os.path.dirname(os.path.abspath(__file__))
UA = 'runcover-villes/1.0 (+https://github.com/runcover-app/runcover-villes; supportruncover@gmail.com)'
KINDS = ['primary', 'primary_link', 'secondary', 'secondary_link', 'tertiary', 'tertiary_link', 'unclassified',
         'residential', 'living_street', 'pedestrian', 'footway', 'path', 'track', 'steps']  # 15 = voie de service (bonus)
USEFUL = f"""type = 'way' AND geometry IS NOT NULL
  AND (highway IN ({','.join(repr(k) for k in KINDS)}) OR (highway = 'service' AND coalesce(service, '') IN ('', 'alley')
       AND coalesce(access, '') NOT IN ('customers', 'delivery', 'permit', 'military', 'agricultural', 'forestry')))
  AND coalesce(access, '') NOT IN ('private', 'no') AND coalesce(foot, '') NOT IN ('private', 'no')
  AND coalesce(footway, '') NOT IN ('sidewalk', 'crossing') AND coalesce(tunnel, '') NOT IN ('yes', 'building_passage')"""
EDGE = 0.05  # marge de lecture (degrés) autour d'une région, pour couper les rues pareil des deux côtés

lib = None

def core():
    global lib
    if lib is None:
        so = '/tmp/carres.so'
        subprocess.run(['g++', '-O3', '-shared', '-fPIC', '-o', so, f'{HERE}/carres.cpp', '-lz'], check=True)
        lib = ctypes.CDLL(so)
        lib.build.restype = ctypes.c_int64
    return lib

def database():
    db = duckdb.connect()
    for e in ('spatial', 'httpfs'):
        db.execute(f'INSTALL {e}; LOAD {e};')
    db.execute("SET http_retries = 8; SET http_retry_wait_ms = 1000; SET memory_limit = '9GB'; SET temp_directory = '/tmp/duck'")
    return db

def box(z, x, y):
    n = 1 << z
    lat = lambda t: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)

def again(fn, tries=4):
    for k in range(tries):
        try:
            return fn()
        except Exception:
            print(traceback.format_exc()[-1200:], flush=True)
            if k == tries - 1:
                raise
            time.sleep(20 * (k + 1))

def gh(*args):
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True).stdout

def published():
    return {a['name']: a['size'] for a in json.loads(gh('release', 'view', TAG, '--json', 'assets'))['assets']}

def cells7(db, source, x5, y5, only=None):
    """Range les carrés de chaque région z7 dans un fichier brut ; renvoie (fichier, mesures)."""
    raw, stats = f'/tmp/brut-{x5}-{y5}', np.zeros(3)
    if os.path.exists(raw):
        os.remove(raw)
    for cx in range(x5 * 4, x5 * 4 + 4):
        for cy in range(y5 * 4, y5 * 4 + 4):
            if only and (cx, cy) not in only:
                continue
            a, b, c, d = box(7, cx, cy)
            r = db.execute(f"""SELECT id, highway, name, ST_AsWKB(geometry) g FROM {source}
              WHERE bbox.xmin <= {c + EDGE} AND bbox.xmax >= {a - EDGE} AND bbox.ymin <= {d + EDGE} AND bbox.ymax >= {b - EDGE} AND {USEFUL}
              ORDER BY id""").fetchnumpy()
            if not len(r['id']):
                continue
            geo = shapely.from_wkb(np.array([bytes(g) for g in r['g']], dtype=object))
            line = shapely.get_type_id(geo) == 1
            ids = np.ascontiguousarray(np.ma.getdata(r['id'])[line], dtype=np.int64)
            hw, nm = np.ma.getdata(r['highway'])[line], r['name'][line]
            geo = geo[line]
            nm = [None if (v is None or v is np.ma.masked or v != v) else str(v).strip() or None for v in nm]
            kind = {k: i for i, k in enumerate(KINDS)}
            cls = np.array([kind.get(k, 15) for k in hw], dtype=np.uint8)
            table = {v: i for i, v in enumerate(dict.fromkeys(v for v in nm if v))}
            name = np.array([table[v] if v else -1 for v in nm], dtype=np.int32)
            text = [v.encode() for v in table]
            noff = np.concatenate([[0], np.cumsum([len(v) for v in text])]).astype(np.int64)
            off = np.concatenate([[0], np.cumsum(shapely.get_num_coordinates(geo))]).astype(np.int64)
            xy = np.ascontiguousarray(np.rint(shapely.get_coordinates(geo) * 1e7), dtype=np.int32)
            del r, geo, nm
            p = lambda v: v.ctypes.data_as(ctypes.c_void_p)
            n = core().build(ctypes.c_int64(len(ids)), p(ids), p(cls), p(name), p(off), p(xy), b''.join(text), p(noff),
                             cx, cy, raw.encode(), p(stats))
            if n < 0:
                raise RuntimeError('écriture impossible')
    return raw, stats

def assemble(raw, x5, y5, out):
    """Fichier de région : « RCM1 », taille, en-tête (gzip JSON), puis blocs z9 = index (12 octets par carré) + carrés."""
    blocks = collections.defaultdict(list)
    with open(raw, 'rb') as f:
        size = os.path.getsize(raw)
        while f.tell() < size:
            x, y, n = struct.unpack('<III', f.read(12))
            blocks[x >> 5, y >> 5].append((x, y, f.tell(), n))
            f.seek(n, 1)
        listing, at = [], 0
        for (bx, by), tiles in sorted(blocks.items()):
            total = 12 * len(tiles) + sum(t[3] for t in tiles)
            listing.append([bx, by, at, 12 * len(tiles), total])
            at += total
        head = gzip.compress(json.dumps({'v': 1, 'z': 5, 'x': x5, 'y': y5, 'publication': TAG, 'blocs': listing}, separators=(',', ':')).encode(), 9)
        with open(out, 'wb') as o:
            o.write(b'RCM1' + struct.pack('<I', len(head)) + head)
            for _, tiles in sorted(blocks.items()):
                pos = 0
                for x, y, _, n in tiles:
                    o.write(struct.pack('<HHII', x, y, pos, n)); pos += n
                for _, _, p, n in tiles:
                    f.seek(p); o.write(f.read(n))
    return sum(len(t) for t in blocks.values())

def region(db, code):
    x5, y5 = divmod(code, 32)
    t, name = time.time(), f'rues-{x5}-{y5}.rcm'
    a, b, c, d = box(5, x5, y5)
    local = f'/tmp/rues-{x5}-{y5}.parquet'
    again(lambda: db.execute(f"""COPY (SELECT type, id, highway, service, name, access, foot, footway, tunnel, bbox, geometry FROM '{SRC}highways.parquet'
      WHERE bbox.xmin <= {c + EDGE} AND bbox.xmax >= {a - EDGE} AND bbox.ymin <= {d + EDGE} AND bbox.ymax >= {b - EDGE} AND {USEFUL})
      TO '{local}' (FORMAT PARQUET, ROW_GROUP_SIZE 60000)"""))
    read = time.time() - t
    try:
        if not db.execute(f"SELECT count(*) FROM '{local}'").fetchone()[0]:
            return {'region': name, 'carres': 0, 'octets': 0}
        raw, stats = cells7(db, f"'{local}'", x5, y5)
        if not os.path.exists(raw) or not os.path.getsize(raw):
            return {'region': name, 'carres': 0, 'octets': 0}
        tiles = assemble(raw, x5, y5, name)
        os.remove(raw)
    finally:
        os.remove(local)
    size = os.path.getsize(name)
    if size >= 2 * 1024 ** 3:
        raise RuntimeError(f'{name} trop gros : {size}')
    again(lambda: gh('release', 'upload', TAG, name, '--clobber'))
    os.remove(name)
    return {'region': name, 'carres': tiles, 'octets': size, 'morceaux': int(stats[0]), 'km': round(stats[1] / 1000), 'km_bonus': round(stats[2] / 1000),
            'lecture_s': round(read), 'total_s': round(time.time() - t)}

def plan():
    db = database()
    rows = db.execute(f"""SELECT row_group_id, path_in_schema, stats_min_value, stats_max_value, row_group_num_rows FROM parquet_metadata('{SRC}highways.parquet')
      WHERE path_in_schema LIKE 'bbox%'""").fetchall()
    groups = collections.defaultdict(dict)
    for g, col, lo, hi, n in rows:
        groups[g][col.split(', ')[-1]] = (float(lo), float(hi), n)
    weight = collections.Counter()
    for g in groups.values():
        lon0, lon1, lat0, lat1 = g['xmin'][0], g['xmax'][1], g['ymin'][0], g['ymax'][1]
        for x5 in range(32):
            for y5 in range(32):
                a, b, c, d = box(5, x5, y5)
                # Largeur réelle du groupe : un groupe étalé sur une région n'y a qu'une part de ses rues.
                w, h = min(c, lon1) - max(a, lon0), min(d, lat1) - max(b, lat0)
                if w >= 0 and h >= 0:
                    weight[x5 * 32 + y5] += g['xmin'][2] * max(1e-4, min(1, w / max(lon1 - lon0, 1e-9))) * max(1e-4, min(1, h / max(lat1 - lat0, 1e-9)))
    lots = [[0, []] for _ in range(48)]
    for code, w in weight.most_common():
        lot = min(lots, key=lambda e: e[0]); lot[0] += w + 40000; lot[1].append(code)
    lots = [' '.join(map(str, l[1])) for l in lots if l[1]]
    print(len(weight), 'régions,', len(lots), 'lots')
    with open(os.environ.get('GITHUB_OUTPUT', '/dev/stdout'), 'a') as f:
        f.write('lots=' + json.dumps(lots) + '\n')

def lot(codes):
    db, done, report, failed = database(), published(), [], []
    os.makedirs('bilan', exist_ok=True)
    for code in map(int, codes.split()):
        x5, y5 = divmod(code, 32)
        if f'rues-{x5}-{y5}.rcm' in done:
            continue
        try:
            r = again(lambda: region(db, code), 3)
            report.append(r)
        except Exception:
            failed.append(code); report.append({'region': f'rues-{x5}-{y5}.rcm', 'erreur': traceback.format_exc()[-600:]})
        print(report[-1], flush=True)
        json.dump(report, open(f'bilan/{codes.split()[0]}.json', 'w'))
    if failed:
        sys.exit(f'régions en échec : {failed}')

def paris():
    """Paris (75056) et Charenton (94018) : même longueur, à 2 % près, que les fichiers en service ?"""
    sys.path.insert(0, HERE)
    import lire
    db = database()
    a, b, c, d = 2.2, 48.79, 2.5, 48.92
    tx = lambda lon, z: int((lon + 180) / 360 * (1 << z))
    ty = lambda lat, z: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * (1 << z))
    cells = {(x, y) for x in range(tx(a, 7), tx(c, 7) + 1) for y in range(ty(d, 7), ty(b, 7) + 1)}
    x5, y5 = tx(a, 5), ty(b, 5)
    raw, stats = again(lambda: cells7(db, f"'{SRC}highways.parquet'", x5, y5, cells))
    tiles = assemble(raw, x5, y5, 'essai.rcm')
    f = open('essai.rcm', 'rb')
    head, base = lire.entete(f)
    pieces = {}
    for x in range(tx(a, 14), tx(c, 14) + 1):
        for y in range(ty(d, 14), ty(b, 14) + 1):
            for p in lire.carre(f, head, base, x, y):
                if p[0] in pieces and pieces[p[0]] != p:
                    sys.exit(f'morceau différent selon le carré : {p[0]}')
                pieces[p[0]] = p
    report, ok = {'carres': tiles, 'octets': os.path.getsize('essai.rcm'), 'morceaux': len(pieces), 'stats': stats.tolist()}, True
    release = 'https://github.com/runcover-app/runcover-villes/releases/download/v2/'
    for code in ('75056', '94018'):
        shape = shapely.from_geojson(urllib.request.urlopen(urllib.request.Request(f'https://geo.api.gouv.fr/communes/{code}?format=geojson&geometry=contour', headers={'User-Agent': UA})).read())
        shape = shapely.get_geometry(shape, 0) if shapely.get_type_id(shape) == 7 else shape
        lat = shape.centroid.y
        k = np.array([111320 * math.cos(math.radians(lat)), 111200])
        wide = shapely.buffer(shapely.transform(shape, lambda v: v * k), 10)
        shapely.prepare(wide)
        lines = np.array([shapely.LineString(np.array(p[5]) * k) for p in pieces.values()])
        size = shapely.length(lines)
        inside = shapely.length(shapely.intersection(lines, wide)) >= 0.5 * size
        rows = [(p, s) for p, s, i in zip(pieces.values(), size, inside) if i]
        ours = json.loads(gzip.decompress(urllib.request.urlopen(f'{release}{code}.json.gz').read()))
        now = [sum(s[1] for s in ours['segments'] if s[5] == k) / 1e6 for k in (0, 1)]
        new = [sum(s for p, s in rows if p[2] == bool(k)) / 1e3 for k in (0, 1)]
        had = {ours['names'][s[2]] for s in ours['segments'] if s[2] >= 0}
        have = {p[4] for p, _ in rows if p[4]}
        gap = new[0] / now[0] - 1
        report[code] = {'normal_km': [round(now[0], 1), round(new[0], 1)], 'bonus_km': [round(now[1], 1), round(new[1], 1)], 'ecart': round(gap * 100, 2),
                        'noms': [len(had), len(have)], 'noms_perdus': sorted(had - have)[:60], 'noms_nouveaux': sorted(have - had)[:30], 'morceaux': [len(ours['segments']), len(rows)]}
        ok &= abs(gap) < 0.03 and len(had - have) < 0.05 * len(had)
    os.makedirs('bilan', exist_ok=True)
    json.dump(report, open('bilan/paris.json', 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if not ok:
        sys.exit('Paris ne correspond pas : on ne fabrique pas le monde.')

def contours():
    db = database()
    keep = "type = 'relation' AND boundary = 'administrative' AND geometry IS NOT NULL AND try_cast(admin_level AS INT)"
    cols = """id, try_cast(admin_level AS INT) AS admin_level, name, names, place, border_type, "ISO3166-1:alpha2" AS iso, wikidata, bbox, geometry"""
    for name, rule in (('contours-2-7', 'BETWEEN 2 AND 7'), ('contours-8', '= 8'), ('contours-9-11', 'BETWEEN 9 AND 11')):
        again(lambda: db.execute(f"COPY (SELECT {cols} FROM '{SRC}boundaries.parquet' WHERE {keep} {rule}) TO '{name}.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)"))
    again(lambda: db.execute(f"COPY (SELECT * FROM '{SRC}settlements.parquet') TO 'lieux.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)"))
    os.makedirs('bilan', exist_ok=True)
    files = sorted(glob.glob('*.parquet'))
    json.dump([{'fichier': f, 'octets': os.path.getsize(f)} for f in files], open('bilan/contours.json', 'w'))
    for f in files:
        print(f, os.path.getsize(f))
        again(lambda: gh('release', 'upload', TAG, f, '--clobber'))

def fin():
    out = {'fichiers': published(), 'regions': [], 'paris': None, 'contours': None}
    for f in glob.glob('bilan/**/*.json', recursive=True):
        d = json.load(open(f))
        k = os.path.basename(f)
        if k == 'paris.json': out['paris'] = d
        elif k == 'contours.json': out['contours'] = d
        else: out['regions'] += d
    regions = [r for r in out['regions'] if 'erreur' not in r]
    out['total'] = {'octets': sum(out['fichiers'].values()), 'fichiers': len(out['fichiers']), 'km': sum(r.get('km', 0) for r in regions),
                    'km_bonus': sum(r.get('km_bonus', 0) for r in regions), 'morceaux': sum(r.get('morceaux', 0) for r in regions),
                    'echecs': [r['region'] for r in out['regions'] if 'erreur' in r]}
    json.dump(out, open('bilan-monde.json', 'w'), ensure_ascii=False)
    print(json.dumps(out['total'], indent=1))

if __name__ == '__main__':
    {'plan': plan, 'paris': paris, 'contours': contours, 'fin': fin, 'lot': lambda: lot(sys.argv[2])}[sys.argv[1]]()
