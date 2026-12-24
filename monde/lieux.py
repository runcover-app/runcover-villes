"""Complète la copie mondiale, à la même source que les rues (OpenStreetMap US, Layercake) :
  python lieux.py lieux      -> commerces nommés et places piétonnes, par région (publication lieux-1)
  python lieux.py pays       -> code de pays des grands territoires (pays.parquet)
  python lieux.py longueurs  -> longueur des rues de chaque carré (longueurs.bin), pour les totaux"""
import collections, ctypes, gzip, json, math, os, struct, subprocess, sys, time
import numpy as np, shapely
import fabriquer as F
from villes import packed, tile

LIEUX = os.environ.get('LIEUX', 'lieux-1')
AMENITY, SHOP = ['cafe', 'restaurant', 'fast_food', 'bar', 'pub'], ['bakery', 'pastry', 'supermarket', 'convenience', 'greengrocer']
quoted = lambda l: ','.join(repr(v) for v in l)

def ranger(kind, cells):
    """Un fichier par région z5 : « RCP1 », taille, en-tête (blocs z11), puis les blocs (JSON compressé)."""
    regions = collections.defaultdict(list)
    for (x, y) in cells:
        regions[x >> 6, y >> 6].append((x, y))
    os.makedirs('lieux', exist_ok=True)
    for (x5, y5), keys in regions.items():
        body, blocs = [], []
        at = 0
        for k in sorted(keys):
            b = gzip.compress(json.dumps(cells[k], ensure_ascii=False, separators=(',', ':')).encode(), 9)
            blocs.append([k[0], k[1], at, len(b)]); body.append(b); at += len(b)
        head = gzip.compress(json.dumps({'v': 1, 'blocs': blocs}, separators=(',', ':')).encode(), 9)
        with open(f'lieux/{kind}-{x5}-{y5}.rcp', 'wb') as f:
            f.write(b'RCP1' + struct.pack('<I', len(head)) + head + b''.join(body))
    print(kind, len(regions), 'fichiers', sum(len(v) for v in cells.values()), 'lignes', flush=True)

def lieux():
    db = F.database()
    F.again(lambda: db.execute(f"""CREATE OR REPLACE TABLE c AS SELECT name[1] AS n, CASE WHEN amenity IN ({quoted(AMENITY)}) THEN amenity ELSE shop END AS k,
        ST_AsWKB(ST_PointOnSurface(geometry)) AS g FROM '{F.SRC}pois.parquet'
        WHERE geometry IS NOT NULL AND name[1] IS NOT NULL AND (amenity IN ({quoted(AMENITY)}) OR shop IN ({quoted(SHOP)}))"""))
    cells = collections.defaultdict(list)
    cur = db.execute('SELECT n, k, g FROM c')
    while rows := cur.fetchmany(200000):
        xy = shapely.get_coordinates(shapely.from_wkb([bytes(r[2]) for r in rows]))
        for r, (x, y) in zip(rows, xy):
            cells[tile(x, y, 11)].append([r[0].strip(), r[1], round(y, 5), round(x, 5)])
    ranger('commerces', cells)
    db.execute('DROP TABLE c')
    F.again(lambda: db.execute(f"""CREATE OR REPLACE TABLE p AS SELECT id, type, ST_AsWKB(geometry) AS g FROM '{F.SRC}highways.parquet'
        WHERE highway IN ('pedestrian', 'footway') AND ST_GeometryType(geometry)::VARCHAR IN ('POLYGON', 'MULTIPOLYGON')
        AND coalesce(access, '') NOT IN ('private', 'no') AND coalesce(foot, '') NOT IN ('private', 'no')
        AND coalesce(footway, '') NOT IN ('sidewalk', 'crossing', 'traffic_island', 'island')"""))
    cells = collections.defaultdict(list)
    cur = db.execute('SELECT id, type, g FROM p')
    while rows := cur.fetchmany(50000):
        for (i, t, _), g in zip(rows, shapely.from_wkb([bytes(r[2]) for r in rows])):
            h = shapely.get_coordinates(shapely.convex_hull(g))
            if len(h) < 3:
                continue
            m = h * [111320 * math.cos(math.radians(h[0][1])), 111132]
            if len(m) > 400: m = m[::len(m) // 200]
            size = math.sqrt(((m[:, None] - m[None]) ** 2).sum(-1).max())
            if size < 10:
                continue
            row = [-(int(i) * 2 + (t == 'relation')), round(size, 1), packed(g)]
            a, b, c, d = g.bounds
            (x0, y0), (x1, y1) = tile(a, d, 11), tile(c, b, 11)
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    cells[x, y].append(row)
    ranger('places', cells)

def pays():
    db = F.database()
    F.again(lambda: db.execute(f"""COPY (SELECT id, try_cast(admin_level AS INT) AS niveau, coalesce("ISO3166-1:alpha2", split_part("ISO3166-2", '-', 1)) AS iso
        FROM '{F.SRC}boundaries.parquet' WHERE type = 'relation' AND boundary = 'administrative' AND try_cast(admin_level AS INT) BETWEEN 2 AND 8
        AND coalesce("ISO3166-1:alpha2", "ISO3166-2") IS NOT NULL) TO 'pays.parquet' (FORMAT PARQUET)"""))
    print(db.execute("SELECT count(*), count(DISTINCT iso) FROM 'pays.parquet'").fetchone())

def longueurs():
    subprocess.run(['g++', '-O3', '-shared', '-fPIC', '-o', '/tmp/longueurs.so', f'{F.HERE}/longueurs.cpp', '-lz'], check=True)
    lib = ctypes.CDLL('/tmp/longueurs.so'); lib.sommes.restype = ctypes.c_int64
    names = sorted(n for n in F.published() if n.startswith('rues-'))
    from concurrent.futures import ThreadPoolExecutor
    def one(name):
        F.again(lambda: F.gh('release', 'download', F.TAG, '-p', name, '-D', '/tmp/r', '--clobber'))
        b = np.memmap(f'/tmp/r/{name}', dtype=np.uint8, mode='r')
        n, = struct.unpack('<I', bytes(b[4:8]))
        head, out = json.loads(gzip.decompress(bytes(b[8:8 + n]))), []
        for _, _, off, size, _ in head['blocs']:
            at = 8 + n + off
            v = np.zeros(size // 12)
            if lib.sommes(ctypes.c_void_p(b.ctypes.data + at), ctypes.c_int64(size // 12), ctypes.c_void_p(b.ctypes.data + at + size), v.ctypes.data_as(ctypes.c_void_p)) != 0:
                raise RuntimeError(f'{name} illisible')
            i = np.frombuffer(bytes(b[at:at + size]), dtype=[('x', '<u2'), ('y', '<u2'), ('o', '<u4'), ('n', '<u4')])
            out.append(np.stack([i['y'].astype(np.uint32) * 16384 + i['x'], np.rint(v).astype(np.uint32)], 1))
        del b
        os.remove(f'/tmp/r/{name}')
        return np.concatenate(out) if out else np.zeros((0, 2), np.uint32)
    with ThreadPoolExecutor(6) as pool:
        a = np.concatenate(list(pool.map(one, names)))
    a = a[np.argsort(a[:, 0])]
    a = a[a[:, 1] > 0]
    open('longueurs.bin', 'wb').write(gzip.compress(a.astype('<u4').tobytes(), 6))
    print(len(names), 'fichiers', len(a), 'carrés', round(a[:, 1].sum(dtype=np.float64) / 1000), 'km', flush=True)

if __name__ == '__main__':
    {'lieux': lieux, 'pays': pays, 'longueurs': longueurs}[sys.argv[1]]()
