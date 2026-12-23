"""Essai « monde entier » : lit les données OpenStreetMap publiées par OpenStreetMap US (Layercake)
et mesure, sans rien changer aux villes en service :
  1. les territoires administratifs autour de 900 villes de tous les pays ;
  2. les rues de quelques villes, comparées aux fichiers déjà publiés ;
  3. la taille d'une copie mondiale des seules rues et chemins utiles."""
import gzip, json, math, os, shutil, sys, time, traceback, urllib.request
import duckdb, shapely
from shapely import wkb
from shapely.affinity import scale as stretch

SRC = 'https://data.openstreetmap.us/layercake/'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
db = duckdb.connect()
for e in ('spatial', 'httpfs'):
    db.execute(f'INSTALL {e}; LOAD {e};')
log = {}

def save(name, data):
    with open(f'{OUT}/{name}', 'w') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))

def fetch(name):
    t = time.time()
    # La demande se présente : nom du projet et adresse de contact.
    ask = urllib.request.Request(SRC + name, headers={'User-Agent': 'runcover-villes/1.0 (+https://github.com/runcover-app/runcover-villes; supportruncover@gmail.com)'})
    with urllib.request.urlopen(ask) as res, open(name, 'wb') as f:
        shutil.copyfileobj(res, f, 1 << 20)
    log[name] = {'octets': os.path.getsize(name), 'secondes': round(time.time() - t, 1)}

def km(lat):
    return 111.32 * math.cos(math.radians(lat)), 110.57

def step(fn):
    t = time.time()
    try:
        fn()
    except Exception:
        log[fn.__name__ + '_erreur'] = traceback.format_exc()[-1500:]
        print(traceback.format_exc())
    log[fn.__name__] = round(time.time() - t, 1)
    save('journal.json', log)

points = json.load(open(os.path.join(os.path.dirname(__file__), 'points.json')))

def territoires():
    fetch('boundaries.parquet')
    db.execute('CREATE TABLE pts(i INT, lat DOUBLE, lng DOUBLE)')
    db.executemany('INSERT INTO pts VALUES (?,?,?)', [(p[0], p[4], p[5]) for p in points])
    rows = db.execute("""
      SELECT p.i, b.id, try_cast(b.admin_level AS INT) lv, b.name[1] nom, b.names['fr'][1] fr, b.place, b.border_type,
             b."ISO3166-1:alpha2" iso, b.wikidata,
             ST_Area(b.geometry) * 111.32 * 110.57 * cos(radians(p.lat)) km2
      FROM pts p JOIN 'boundaries.parquet' b
        ON p.lng BETWEEN b.bbox.xmin AND b.bbox.xmax AND p.lat BETWEEN b.bbox.ymin AND b.bbox.ymax
      WHERE b.type = 'relation' AND b.boundary = 'administrative' AND b.geometry IS NOT NULL
        AND ST_Contains(b.geometry, ST_Point(p.lng, p.lat))
      ORDER BY 1, 3""").fetchall()
    save('territoires.json', [[*r[:9], round(r[9], 2)] for r in rows])

def lieux():
    fetch('settlements.parquet')
    rows = db.execute("""
      SELECT p.i, s.id, s.place, s.name[1], s.wikidata, s.population::VARCHAR,
             sqrt(pow((ST_X(ST_Centroid(s.geometry)) - p.lng) * 111.32 * cos(radians(p.lat)), 2) + pow((ST_Y(ST_Centroid(s.geometry)) - p.lat) * 110.57, 2)) d
      FROM pts p JOIN 'settlements.parquet' s
        ON s.bbox.xmin BETWEEN p.lng - 0.25 AND p.lng + 0.25 AND s.bbox.ymin BETWEEN p.lat - 0.2 AND p.lat + 0.2
      WHERE s.type = 'node' AND s.place IN ('city', 'town', 'village', 'municipality') AND s.geometry IS NOT NULL
      QUALIFY row_number() OVER (PARTITION BY p.i ORDER BY (CASE s.place WHEN 'city' THEN 1 WHEN 'town' THEN 2 ELSE 4 END) * (1 + d)) <= 4
      ORDER BY 1""").fetchall()
    save('lieux.json', [[*r[:6], round(r[6], 2)] for r in rows])

CLASSES = "('primary','primary_link','secondary','secondary_link','tertiary','tertiary_link','unclassified','residential','living_street','pedestrian','footway','path','track','steps')"
USEFUL = f"""type = 'way' AND highway IN {CLASSES}
  AND coalesce(access, '') NOT IN ('private', 'no') AND coalesce(foot, '') NOT IN ('private', 'no')
  AND coalesce(footway, '') NOT IN ('sidewalk', 'crossing') AND coalesce(tunnel, '') NOT IN ('yes', 'building_passage')"""

def rues_de(shape, lat):
    """Longueur utile (km) des rues dont la moitié au moins est dans le contour, par type."""
    x0, y0, x1, y1 = shape.bounds
    t = time.time()
    rows = db.execute(f"""SELECT id, highway, name, ST_AsWKB(geometry) FROM '{SRC}highways.parquet'
      WHERE bbox.xmin <= {x1} AND bbox.xmax >= {x0} AND bbox.ymin <= {y1} AND bbox.ymax >= {y0} AND {USEFUL}
        AND geometry IS NOT NULL""").fetchall()
    read = time.time() - t
    kx, ky = km(lat)
    flat = stretch(shape, kx, ky, origin=(0, 0))
    shapely.prepare(flat)
    by, n, named = {}, 0, 0.0
    for _, cls, name, blob in rows:
        line = stretch(wkb.loads(bytes(blob)), kx, ky, origin=(0, 0))
        if line.geom_type != 'LineString' or line.length == 0:
            continue
        part = line.length if flat.contains(line) else line.intersection(flat).length
        if part <= 0:
            continue
        by[cls] = by.get(cls, 0) + part
        named += part if name else 0
        n += 1
    return {'km': round(sum(by.values()), 1), 'km_nommes': round(named, 1), 'voies': n, 'lecture_s': round(read, 1),
            'types': {k: round(v, 1) for k, v in sorted(by.items(), key=lambda e: -e[1])}}

# Villes connues : [code publié, relation OSM]
KNOWN = [['75056', 7444], ['94018', None], ['69123', 120965], ['13055', 76469], ['IT43992', 43992], ['QA27332', 27332]]
# Villes nouvelles : une relation par ville, trouvée au point donné par le plus petit territoire de 20 à 3 000 km².
NEW = [['Nairobi', -1.286, 36.817], ['Lagos', 6.455, 3.394], ['Dakar', 14.693, -17.447], ['Le Caire', 30.044, 31.236],
       ['Le Cap', -33.925, 18.424], ['Dubaï', 25.077, 55.309], ['Mumbai', 19.076, 72.878], ['Dhaka', 23.78, 90.407],
       ['Séoul', 37.566, 126.978], ['Pékin', 39.904, 116.407], ['Taipei', 25.037, 121.564], ['Hanoï', 21.028, 105.854],
       ['São Paulo', -23.55, -46.633], ['Buenos Aires', -34.604, -58.382], ['Mexico', 19.433, -99.133], ['Bogota', 4.711, -74.072],
       ['Lima', -12.046, -77.043], ['Santiago', -33.449, -70.669], ['Moscou', 55.751, 37.618], ['Auckland', -36.848, 174.763],
       ['Suva', -18.142, 178.442], ['Reykjavik', 64.147, -21.943], ['Papeete', -17.535, -149.57], ['Tel Aviv', 32.085, 34.782]]

def rues():
    base = 'https://github.com/runcover-app/runcover-villes/releases/download/v2/'
    manifest = {c['code']: c for c in json.load(urllib.request.urlopen(base + 'manifest.json'))['cities']}
    out = []
    for code, rel in KNOWN:
        m = manifest.get(code)
        if not m:
            out.append([code, None]); continue
        if rel is None:
            r = db.execute("SELECT id, ST_AsWKB(geometry) FROM 'boundaries.parquet' WHERE type='relation' AND admin_level='8' AND name[1]=? AND bbox.xmin BETWEEN 2.2 AND 2.6 AND bbox.ymin BETWEEN 48.7 AND 48.95", [m['name']]).fetchone()
        else:
            r = db.execute("SELECT id, ST_AsWKB(geometry) FROM 'boundaries.parquet' WHERE type='relation' AND id=?", [rel]).fetchone()
        if not r:
            out.append([code, m['name'], 'contour absent']); continue
        shape = wkb.loads(bytes(r[1]))
        got = rues_de(shape, shape.centroid.y)
        # Même mesure sur le fichier publié : longueur brute de toutes ses rues.
        file = json.loads(gzip.decompress(urllib.request.urlopen(f'{base}{code}.json.gz').read()))
        ours = sum(s[1] for s in file['segments']) / 1e6
        named = sum(s[1] for s in file['segments'] if s[2] >= 0) / 1e6
        out.append([code, m['name'], {'publie_km': round(ours, 1), 'publie_nommes_km': round(named, 1), 'publie_octets': m['bytes'], **got}])
        save('rues.json', out)
    for name, lat, lng in NEW:
        try:
            r = db.execute("""SELECT id, name[1], admin_level, ST_AsWKB(geometry), ST_Area(geometry)*111.32*110.57*cos(radians(?)) a FROM 'boundaries.parquet'
              WHERE type='relation' AND boundary='administrative' AND geometry IS NOT NULL AND ? BETWEEN bbox.xmin AND bbox.xmax AND ? BETWEEN bbox.ymin AND bbox.ymax
                AND ST_Contains(geometry, ST_Point(?, ?)) AND a BETWEEN 20 AND 3000 ORDER BY a LIMIT 1""", [lat, lng, lat, lng, lat]).fetchone()
            if not r:
                out.append([name, None, 'aucun territoire de 20 à 3000 km²']); continue
            shape = wkb.loads(bytes(r[3]))
            out.append([name, r[1], {'relation': r[0], 'niveau': r[2], 'km2': round(r[4]), **rues_de(shape, lat)}])
        except Exception as e:
            out.append([name, None, str(e)[:300]])
        save('rues.json', out)

def taille():
    cols = db.execute(f"""SELECT path_in_schema c, sum(total_compressed_size) s, count(*) groupes FROM parquet_metadata('{SRC}highways.parquet') GROUP BY 1 ORDER BY 2 DESC""").fetchall()
    kinds = db.execute(f"SELECT highway, count(*) FROM '{SRC}highways.parquet' WHERE {USEFUL} GROUP BY 1").fetchall()
    total = db.execute(f"SELECT count(*) FROM '{SRC}highways.parquet'").fetchone()[0]
    save('taille.json', {'colonnes': cols, 'utiles': kinds, 'total': total})

for fn in (territoires, lieux, rues):
    step(fn)
print(json.dumps(log, indent=1)[:4000])
