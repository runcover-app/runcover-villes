"""Fabrique le fichier mondial des villes de Runcover : contour, département, région, pays et découpages
officiels de chaque ville, lus dans notre copie des contours OpenStreetMap (publication monde-1).

Pays déjà réglés (pays.json) : leurs niveaux administratifs. Partout ailleurs, une seule règle :
  1. une ville est un territoire qui porte le nom (ou l'identifiant Wikidata) d'une ville réelle située dedans ;
     un pays entier qui est lui-même une ville (même identifiant) est une ville ;
  2. le niveau le plus fréquent parmi ces villes est le niveau communal du pays : il couvre le reste ;
     un morceau de moins de 8 km² laisse la place au territoire au-dessus ;
  3. une grande ville que son pays découpe en morceaux est réunie (grandes.py) ;
  4. là où aucune limite n'existe, le bâti continu autour du centre, lu dans les rues (formes.py) ;
     un cercle selon la population seulement s'il n'y a aucune rue.

Quartiers, en Europe (pays.json, « europe ») : la copie choisit elle-même les découpages à afficher et leurs noms ;
  a. un niveau est gardé s'il a au moins deux morceaux et couvre au moins les trois quarts des rues de la ville ; le plus large et le plus fin ;
  b. chaque morceau prend son nom en lettres latines quand OpenStreetMap en a un : le nom local s'il l'est déjà,
     sinon sa version latine officielle, sinon l'anglais ; à défaut, le nom local tel quel ;
  c. le mot administratif que les morceaux partagent est retiré, avec le mot de liaison qui le suit (« Arrondissement
     de Gueliz » → « Gueliz »), sauf s'il ne reste qu'un numéro ;
  d. la ville porte le nom du lieu, pas celui de l'administration (« Göteborg », pas « Göteborgs Stad »).
Partout où la copie choisit : un quartier ne peut pas être la ville. Un découpage dont un morceau contient plus de
la moitié des kilomètres de rues de la ville est refusé (villes d'au moins 300 km de rues).
Un découpage doit aussi parler aux habitants ; sont refusés :
  - les tranches : la majorité des morceaux sont le même lieu à une lettre ou un numéro près (« Pembroke East A »,
    « Pembroke East B » : découpage électoral), pour trois lieux au moins. Une numérotation de la ville entière
    (« Municipio IV », « Kreis 3 », arrondissements) n'en est pas une et reste ;
  - les grandes numérotations : plus de trente morceaux, dont la majorité ne sont qu'un même mot suivi d'un numéro
    (« Ward 1 » à « Ward 195 ») ; jusqu'à trente, la numérotation reste (arrondissements, « Municipio IV ») ;
  - les lieux-dits : la majorité des morceaux sont eux-mêmes des lieux-dits (place = locality), terres nommées ;
  - le doublon : de deux niveaux qui découpent la ville pareil, seul le plus bas reste (« Brooklyn », pas « Kings County »).

Pays sans découpage officiel sous la commune (pays.json, « points ») : la règle a s'applique aussi ; une ville qu'elle
laisse sans quartiers prend les grands quartiers qu'OpenStreetMap ne connaît que comme des points (place = suburb ou
quarter), s'il y en a au moins trois et si la ville a au moins 300 km de rues : chaque rue va au point le plus
proche, sur un seul niveau. Les villes sans contour officiel, dessinées par leur bâti, suivent la même règle."""
import collections, gzip, json, math, multiprocessing, os, re, struct, subprocess, sys, time, unicodedata
import duckdb, numpy as np, shapely
from babel import Locale
from shapely.affinity import scale as stretch
from formes import Trame, forme
import grandes

TAG = os.environ.get('PUBLICATION', 'monde-1')
HERE = os.path.dirname(os.path.abspath(__file__))
MIN, NAMED, MAX, FILL = 8, 600, 12000, 3000   # km² : morceau trop petit, ville usuelle, ville au plus, repli au plus
log, t0 = {}, time.time()

def say(k, v=None):
    log[k] = [round(time.time() - t0), v]
    print(k, *log[k], flush=True)

def norm(s):
    s = unicodedata.normalize('NFKD', s or '').lower()
    return re.sub(r'[\W_]+', ' ', ''.join(c for c in s if not unicodedata.combining(c))).strip()

def latin(s):
    k = collections.Counter('latin' if 'LATIN' in unicodedata.name(ch, '') else 'autre' for ch in s or '' if ch.isalpha())
    return not k or k.most_common(1)[0][0] == 'latin'

def partie_latine(s):
    """« Agdal-Riyad مقاطعة أكدال الرياض » → « Agdal-Riyad » : d'un nom écrit en plusieurs écritures à la suite, la partie
    en lettres latines. None si le nom n'en mêle pas, ou s'il n'y reste pas un vrai nom."""
    mots = (s or '').split()
    sorte = lambda m: {('latin' if 'LATIN' in unicodedata.name(ch, '') else 'autre') for ch in m if ch.isalpha()}
    k = [sorte(m) for m in mots]
    if not any(x == {'latin'} for x in k) or not any('autre' in x for x in k):
        return None
    suites, cur = [], []   # la plus longue suite de mots latins : les chiffres de l'autre écriture n'en sont pas
    for m, x in zip(mots, k):
        if 'autre' in x:
            suites.append(cur); cur = []
        else:
            cur.append(m)
    garde = max(suites + [cur], key=lambda g: sum(ch.isalpha() for m in g for ch in m))
    while garde and not any(ch.isalnum() for ch in garde[-1]): garde.pop()
    while garde and not any(ch.isalnum() for ch in garde[0]): garde.pop(0)
    out = ' '.join(garde).strip(' -–—/|()[]')
    return out if sum(ch.isalpha() for ch in out) >= 3 else None

def langue(noms):
    """noms : [(local, {langue: nom})] d'un niveau. Chaque morceau prend son nom en lettres latines quand
    OpenStreetMap en a un (règle b) : le nom local s'il l'est déjà, ou sa partie latine s'il mêle plusieurs écritures,
    sinon sa version latine officielle, sinon l'anglais ; à défaut, le nom local tel quel."""
    ordre = [k for k, _ in collections.Counter(k for _, d in noms for k in d if k.endswith('-Latn') and d[k]).most_common()]
    out = []
    for a, d in noms:
        if partie_latine(a):
            out.append(partie_latine(a))
        elif latin(a):
            out.append(a)
        else:
            out.append(next((d[k] for k in ordre if d.get(k)), None) or d.get('en') or a)
    return out

ROMAIN = re.compile(r'^[IVXLCDM]+\.?$')
vrai = lambda t: sum(c.isalpha() for c in t) >= 3 and not ROMAIN.match(t)

LIAISON = re.compile(r"^(de la |de l['’]|de los |de las |de |d['’]|du |des |del |della |dello |dei |degli |di |da |do |dos |das |of the |of |von |van )", re.I)

def sans_mot_commun(noms):
    """Retire le ou les mots de début, puis de fin, que les morceaux partagent : tous, ou au moins 8 sur 10 s'ils sont
    cinq ou plus. Rien n'est retiré s'il ne reste pas un vrai nom à chacun (« Municipio 1 » reste entier)."""
    if len(noms) < 3:
        return noms
    T = [x.split() for x in noms]
    for side in (0, 1):
        end = lambda t, k: (t[k] if side == 0 else t[-1 - k]).lower()
        firsts = collections.Counter(end(t, 0) for t in T if len(t) > 1)
        if not firsts:
            continue
        top, c = firsts.most_common(1)[0]
        if c < len(T) and (len(T) < 5 or c < .8 * len(T)):
            continue
        who = [i for i, t in enumerate(T) if len(t) > 1 and end(t, 0) == top]
        k = 1
        while all(len(T[i]) > k + 1 for i in who) and len({end(T[i], k) for i in who}) == 1:
            k += 1
        cut = {i: (T[i][k:] if side == 0 else T[i][:-k]) for i in who}
        if side == 0:   # le mot de liaison part avec le mot retiré : « Arrondissement de Gueliz » → « Gueliz »
            cut = {i: (LIAISON.sub('', ' '.join(c)).split() or c) for i, c in cut.items()}
        out = [' '.join(cut[i]).strip(' "«»„“”-–') if i in cut else ' '.join(t) for i, t in enumerate(T)]
        if all(any(vrai(w) for w in c) for c in cut.values()) and all(out) and len(set(out)) == len(set(' '.join(t) for t in T)):
            T = [o.split() for o in out]
    return [' '.join(t) for t in T]

LIENS = {'-', 'and', 'et', 'und', 'och', 'og', 'en', 'e', 'y', 'i', 'ja', 'ir', 'un', 'és', 'και', 'и', 'і', 'та'}

def porte_le_nom(territoire, lieu):
    """« Göteborgs Stad » porte le nom de « Göteborg » : le nom du lieu y tient, à deux lettres d'accord près.
    Pas dans un nom double : « Ikast-Brande » n'est pas « Ikast »."""
    mots = lambda t: norm(re.sub(r'[-–—/&]', ' - ', t or '').replace(' - ', ' liennn ')).replace('liennn', '-').split()
    a, b = mots(territoire), mots(lieu)
    if not b or len(''.join(b)) < 3 or a == b:
        return False
    for k in range(len(a) - len(b) + 1):
        if a[k:k + len(b) - 1] == b[:-1] and a[k + len(b) - 1].startswith(b[-1]) and len(a[k + len(b) - 1]) - len(b[-1]) <= 2:
            around = a[k - 1:k] + a[k + len(b):k + len(b) + 1]
            if not LIENS & set(around):
                return True
    return False

CHIFFRE = re.compile(r'^(\d{1,4}|[ivxlc]{1,6})$')

def numerotation(noms):
    """Part des morceaux qui ne sont qu'un même mot suivi d'un numéro (« Ward 1 », « Ward 2 »…)."""
    cles = collections.Counter()
    for nom in noms:
        t = norm(nom).split()
        for k, mot in enumerate(t):
            if CHIFFRE.match(mot) and len(t) > 1:
                cles[tuple(t[:k] + ['#'] + t[k + 1:])] += 1; break
    return max(cles.values(), default=0) / len(noms)

def cellules(zone, points):
    """Chaque point reçoit ce qui est plus près de lui que des autres, dans la ville."""
    cells = shapely.voronoi_polygons(shapely.MultiPoint([(q[2], q[3]) for q in points]), extend_to=zone.envelope).geoms
    at, out = shapely.STRtree(list(cells)), []
    for q in points:
        hit = at.query(shapely.Point(q[2], q[3]), predicate='intersects')
        piece = packed(shapely.simplify(cells[int(hit[0])].intersection(zone), .00003)) if len(hit) else []
        if piece: out.append([-int(q[0]), 10, q[1], piece])
    return out

SERIE = re.compile(r'^([a-z]|\d{1,4}|[ivxlc]{1,6})$')

def tranches(noms):
    """Part des morceaux qui sont des tranches d'un lieu : même nom qu'un autre morceau à une lettre ou un numéro près
    (« Pembroke East A », « Pembroke East B »). Nulle s'il y a moins de trois lieux ainsi tranchés : un seul mot suivi
    d'un numéro (« Municipio IV », « Kreis 3 ») est une numérotation de la ville, pas des tranches."""
    cles = collections.defaultdict(set)
    for i, nom in enumerate(noms):
        t = norm(nom).split()
        for k, mot in enumerate(t):
            if SERIE.match(mot) and len(t) > 1:
                cles[tuple(t[:k] + ['#'] + t[k + 1:])].add((i, mot))
    series = {c: v for c, v in cles.items() if len({m for _, m in v}) >= 2}
    if len(series) < 3:
        return 0
    return len({i for v in series.values() for i, _ in v}) / len(noms)

def couverture(zone, morceaux, table):
    """Part des rues de la ville que le découpage couvre. Sous 300 km de rues, la mesure par carrés z14 n'est pas
    assez fine : la part de la surface en tient lieu."""
    ensemble = shapely.union_all([g.intersection(zone) for g in morceaux])
    km = longueur({-1: zone, 0: ensemble}, table)
    return km[0] / km[-1] if km[-1] >= 300 else ensemble.area / zone.area

def plus_grande_part(zone, morceaux, table):
    """Part des kilomètres de rues de la ville que contient le morceau qui en a le plus. 0 si la ville a moins de
    300 km de rues : la mesure, faite par carrés z14, n'y est pas assez fine pour trancher."""
    km = longueur({-1: zone, **dict(enumerate(morceaux))}, table)
    return max(km[i] for i in range(len(morceaux))) / km[-1] if km[-1] >= 300 and morceaux else 0

def tile(lon, lat, z):
    n = 1 << z
    r = math.radians(max(-85, min(85, lat)))
    return max(0, min(n - 1, int((lon + 180) / 360 * n))), max(0, min(n - 1, int((1 - math.asinh(math.tan(r)) / math.pi) / 2 * n)))

def packed(g):
    """Polygones en entiers (millionièmes de degré), chaque point en écart avec le précédent."""
    out = []
    for p in (g.geoms if g.geom_type in ('MultiPolygon', 'GeometryCollection') else [g]):
        if p.geom_type != 'Polygon' or p.is_empty:
            continue
        rings = []
        for ring in (p.exterior, *p.interiors):
            c = np.rint(np.asarray(ring.coords)[:, :2] * 1e6).astype(np.int64)
            keep = np.concatenate([[True], np.any(np.diff(c, axis=0) != 0, axis=1)])
            c = c[keep]
            if len(c) < 4:
                continue
            rings.append(np.concatenate([c[:1], np.diff(c, axis=0)]).ravel().tolist())
        if rings:
            out.append(rings)
    return out

def unpacked(polygons):
    return shapely.make_valid(shapely.MultiPolygon([(rings[0], rings[1:]) for rings in ([np.cumsum(np.array(r).reshape(-1, 2), 0) / 1e6 for r in p] for p in polygons)]))

def longueur(areas, table):
    """Kilomètres de rues dans chaque territoire : somme des carrés z14 dont le centre est dedans."""
    if longueur.memo[0] is not table:   # l'index de la table n'est construit qu'une fois
        longueur.memo = (table, table[:, 0].astype(np.int64), np.concatenate([[0], np.cumsum(table[:, 1], dtype=np.float64)]))
    key, cum, out = longueur.memo[1], longueur.memo[2], {}
    for x, g in areas.items():
        X, Y, ends = [], [], []
        for ring in shapely.get_rings(shapely.get_parts(g)):
            c = shapely.get_coordinates(ring)
            X.append((c[:, 0] + 180) / 360 * 16384)
            Y.append((1 - np.arcsinh(np.tan(np.radians(np.clip(c[:, 1], -85.05, 85.05)))) / np.pi) / 2 * 16384)
        if not X:
            out[x] = 0; continue
        x1, y1 = np.concatenate([v[:-1] for v in X]), np.concatenate([v[:-1] for v in Y])
        x2, y2 = np.concatenate([v[1:] for v in X]), np.concatenate([v[1:] for v in Y])
        lo, hi = np.ceil(np.minimum(y1, y2) - .5).astype(np.int64), np.ceil(np.maximum(y1, y2) - .5).astype(np.int64)
        k = np.repeat(np.arange(len(lo)), hi - lo)          # une ligne de carrés par côté traversé
        row = lo[k] + np.arange(len(k)) - np.repeat(np.cumsum(hi - lo) - (hi - lo), hi - lo)
        cross = x1[k] + (row + .5 - y1[k]) * (x2[k] - x1[k]) / (y2[k] - y1[k])
        o = np.lexsort((cross, row))
        row, col = row[o], np.clip(np.ceil(cross[o] - .5), 0, 16384).astype(np.int64)
        at = np.searchsorted(key, row * 16384 + col)
        out[x] = float((cum[at[1::2]] - cum[at[0::2]]).sum() / 1000)
    return out

longueur.memo = (None, None, None)

def reunir(job):
    return grandes.reunir(main.trame, *job, *main.aires)

def dessiner(job):
    return forme(main.trame, *job)

def main(source):
    conf = json.load(open(f'{HERE}/pays.json'))
    known, forced, europe, semes = conf['pays'], set(conf['villes_designees']), set(conf['europe']), set(conf['points'])
    db = duckdb.connect()
    db.execute('INSTALL spatial; LOAD spatial;')
    ids, lv, names, wd, iso, geo = [], [], [], [], [], []
    files = [f'{source}/contours-2-7.parquet', f'{source}/contours-8.parquet', f'{source}/contours-9-11.parquet']
    for f in files:
        cur = db.execute(f"""SELECT id, admin_level, name[1], names['fr'][1], names['en'][1], wikidata, iso,
          ST_AsWKB(ST_SimplifyPreserveTopology(geometry, 0.0004)) FROM '{f}' WHERE admin_level <= 10""")
        while rows := cur.fetchmany(20000):
            g = shapely.from_wkb([bytes(r[7]) for r in rows])
            for r, x in zip(rows, g):
                if x is None or x.is_empty:
                    continue
                ids.append(r[0]); lv.append(r[1]); names.append((r[2], r[3], r[4])); wd.append(r[5]); iso.append(r[6]); geo.append(x)
    latn = {}   # version en lettres latines d'un nom écrit autrement (« sr-Latn »)
    for f in files:
        for i, l, k, v in db.execute(f"""SELECT id, admin_level, e.key, e.value[1] FROM (SELECT id, admin_level, unnest(map_entries(names)) AS e
          FROM '{f}' WHERE admin_level BETWEEN 4 AND 10) WHERE e.key LIKE '%-Latn'""").fetchall():
            latn.setdefault((i, int(l)), {})[k] = v
    lieudit = set()   # contours qui sont eux-mêmes des lieux-dits (place=locality) : terres nommées, pas des quartiers
    for f in files:
        lieudit |= set(db.execute(f"SELECT id, admin_level FROM '{f}' WHERE admin_level BETWEEN 7 AND 10 AND place = 'locality'").fetchall())
    geo, lv, n = np.array(geo, dtype=object), np.array(lv), len(ids)
    bad = ~shapely.is_valid(geo)
    geo[bad] = shapely.make_valid(geo[bad])
    rep = shapely.point_on_surface(geo)
    km2 = shapely.area(geo) * 111.32 * 110.57 * np.cos(np.radians(shapely.get_y(rep)))
    say('contours', n)
    # Pays sans contour de pays à la source (frontières discutées : Chine, Inde, Palestine…) : ses
    # provinces, reconnues à leur code officiel, en tiennent lieu là où aucun autre pays n'est tracé.
    seen, codes = {iso[i] for i in range(n) if lv[i] == 2 and iso[i]}, collections.defaultdict(lambda: collections.defaultdict(set))
    for i, l, c in db.execute(f"SELECT id, niveau, iso FROM '{source}/pays.parquet' WHERE iso IS NOT NULL").fetchall():
        if re.fullmatch('[A-Z]{2}', c) and c not in seen:
            codes[c][l].add(i)
    where_id = {(ids[i], int(lv[i])): i for i in range(n)}
    own = np.array([i for i in range(n) if lv[i] == 2 and iso[i]])
    more = []
    for c, d in codes.items():
        for l in sorted(d):   # le premier niveau dont les contours existent
            mine = [where_id[i, l] for i in d[l] if (i, l) in where_id]
            if mine:
                for x in mine:
                    iso[x] = c
                more += mine
                break
    for c, l in conf['provinces_sans_code'].items():   # trous de la source : provinces sans code officiel
        for x in (i for i in range(n) if ids[i] in l):
            iso[x] = c; more.append(x)
    say('pays sans contour', sorted({iso[x] for x in more}))
    def countries(pts):
        out = np.full(len(pts), -1)
        for land in (np.array(more, dtype=int), own):
            if len(land):
                a, b = shapely.STRtree(geo[land]).query(pts, predicate='intersects')
                for i, j in sorted(zip(a, b), key=lambda e: -km2[land[e[1]]]):
                    out[i] = land[j]
        return out
    home = countries(rep)
    country = np.array([iso[h] if h >= 0 else '' for h in home], dtype=object)
    french = Locale('fr').territories
    country_name = {iso[i]: known.get(iso[i], {}).get('nom') or french.get(iso[i]) or names[i][1] or names[i][0] for i in [*more, *own]}
    say('pays')

    use = np.array([i for i in range(n) if lv[i] >= 3 and km2[i] <= 60000])
    tree = shapely.STRtree(geo[use])
    nodes = db.execute(f"""SELECT place, name, names['fr'], names['en'], wikidata, coalesce(population, 0)::BIGINT, ST_X(geometry), ST_Y(geometry), id
      FROM '{source}/lieux.parquet' WHERE type = 'node' AND place IN ('city', 'town', 'municipality', 'village') AND name IS NOT NULL AND geometry IS NOT NULL""").fetchall()
    npts = shapely.points([(r[6], r[7]) for r in nodes])
    where = countries(npts)
    big = np.array([i for i, r in enumerate(nodes) if r[0] != 'village' and (where[i] < 0 or iso[where[i]] not in known)])
    inside = collections.defaultdict(list)
    for i, j in zip(*tree.query(npts[big], predicate='intersects')):
        inside[big[i]].append(use[j])
    say('lieux', len(nodes))
    nn = [set(filter(None, (norm(x) for x in t))) for t in names]
    people = lambda r: max(r[5], {'city': 100000, 'town': 10000, 'municipality': 5000}.get(r[0], 1000)) if not r[5] else r[5]

    def same(area, node, mine):
        if (node[4] and wd[area] == node[4]) or mine & nn[area]:
            return 2
        return int(any(len(m) >= 3 and re.search(rf'(^| ){re.escape(m)}( |$)', x) for m in mine for x in nn[area]))
    cands, state = {}, {}
    for i in big:
        node = nodes[i]
        mine = set(filter(None, (norm(x) for x in node[1:4])))
        c = [(x, same(x, node, mine)) for x in inside[i]]
        c = [(x, k) for x, k in c if k]
        if any(k == 1 for _, k in c):
            # « Ward 115 de X » : trois voisins ou plus du même niveau portent le nom, ce sont des morceaux.
            around = tree.query(shapely.box(node[6] - .5, node[7] - .5, node[6] + .5, node[7] + .5))
            near = collections.Counter(int(lv[use[a]]) for a in around if same(use[a], node, mine))
            c = [(x, k) for x, k in c if k == 2 or near[int(lv[x])] < 3]
        c = sorted((x for x, _ in c), key=lambda x: km2[x])
        fit, larger = [x for x in c if MIN <= km2[x] <= NAMED], [x for x in c if NAMED < km2[x] <= MAX]
        # Du préféré au dernier recours : la plus grande forme usuelle, puis les plus petites, puis les plus grandes.
        order = fit[::-1] + larger or c[-1:] if c and km2[c[-1]] < MIN or fit or larger else []
        h = where[i]
        if h >= 0 and node[4] and wd[h] == node[4] and km2[h] <= MAX:
            order = [h] + order
        if order:
            cands[i] = order
    say('candidats', len(cands))
    at = {i: 0 for i in cands}
    for _ in range(6):
        pick = {}
        for i, c in cands.items():
            if at[i] < len(c):
                pick[c[at[i]]] = max(pick.get(c[at[i]], 0), people(nodes[i]))
        chosen = np.array(sorted(pick, key=lambda x: -km2[x]))
        ct = shapely.STRtree(geo[chosen])
        inner = collections.defaultdict(list)
        for i, j in zip(*ct.query(rep[chosen], predicate='intersects')):
            if i != j and km2[chosen[i]] < km2[chosen[j]]:
                inner[j].append(i)
        gone, province = set(), set()
        for j in range(len(chosen)):
            if j in gone or not inner[j]:
                continue
            rest = [i for i in inner[j] if i not in gone]
            if lv[chosen[j]] == 2 or sum(pick[chosen[i]] for i in rest) <= pick[chosen[j]] / 3:
                gone.update(rest)
            else:
                gone.add(j); province.add(chosen[j])
        if not province:
            break
        for i, c in cands.items():   # écartée comme province : la ville essaie sa forme suivante
            while at[i] < len(c) and c[at[i]] in province:
                at[i] += 1
    chosen = [x for j, x in enumerate(chosen) if j not in gone]
    # Le nom affiché est celui de la ville, pas celui de l'administration (« Nairobi », pas « Comté de Nairobi »).
    called, kept = {}, set(chosen)
    for i, c in cands.items():
        if at[i] < len(c) and c[at[i]] in kept:
            x, r = c[at[i]], nodes[i]
            if x not in called or people(r) > called[x][0]:
                called[x] = (people(r), r[2] or r[3] or r[1])
    say('villes nommées', len(chosen))

    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for x in range(n):
        by[country[x]][int(lv[x])].append(x)
    taken = {x: 'nom' for x in chosen}
    def add(areas, how):
        """Ajoute les territoires qui ne touchent aucune ville déjà prise (ni dedans, ni autour)."""
        areas = np.array([x for x in areas if x not in taken])
        if not len(areas):
            return
        have = np.array(list(taken)) if taken else np.array([], dtype=int)
        skip = set()
        if len(have):
            skip |= set(shapely.STRtree(geo[have]).query(rep[areas], predicate='intersects')[0].tolist())
            skip |= set(shapely.STRtree(geo[areas]).query(rep[have], predicate='intersects')[1].tolist())
        for k, x in enumerate(areas):
            if k not in skip:
                taken[x] = how
    for c, levels in by.items():
        if c in known:
            order = known[c]['commune']
            hand = [x for l in levels.values() for x in l if ids[x] in forced]
            for x in hand:
                taken[x] = 'nom'
        else:
            mine = collections.Counter(int(lv[x]) for x in chosen if country[x] == c)
            order = [l for l, _ in mine.most_common() if l > 2 and np.median(km2[levels[l]]) >= MIN][:1]
    say('niveaux')
    # Par vagues, tous pays ensemble, pour ne construire les index que quelques fois.
    for k in range(4):
        add([x for c, d in known.items() if len(d['commune']) > k for x in by[c][d['commune'][k]]], 'niveau')
    auto, upper = {}, []
    for c, levels in by.items():
        if c in known or not c:
            continue
        mine = collections.Counter(int(lv[x]) for x in chosen if country[x] == c)
        order = [l for l, _ in mine.most_common() if l > 2 and levels[l] and np.median(km2[levels[l]]) >= MIN]
        auto[c] = order[0] if order else None
        if order:
            small = [x for x in levels[order[0]] if km2[x] < MIN and x not in taken]
            if small:
                over = np.array([x for l in levels if 2 < l < order[0] for x in levels[l] if MIN <= km2[x] <= FILL])
                if len(over):
                    best = {}
                    for i, j in zip(*shapely.STRtree(geo[over]).query(rep[np.array(small)], predicate='intersects')):
                        if i not in best or km2[over[j]] < km2[best[i]]:
                            best[i] = over[j]
                    upper += list(set(best.values()))
    add(upper, 'au-dessus')
    add([x for c, l in auto.items() if l for x in by[c][l] if MIN <= km2[x] <= MAX], 'niveau')
    for l in range(8, 3, -1):
        add([x for c, top in auto.items() if l < (top or 9) for x in by[c][l] if MIN <= km2[x] <= FILL], 'reste')
    say('couverture', collections.Counter(taken.values()))

    # Grandes villes coupées en morceaux.
    grille = np.load(f'{source}/trame.npz')
    main.trame = Trame(grille['carres'], grille['cases'])
    wide = np.array([i for i in range(n) if lv[i] >= 3 and km2[i] <= 100000])
    wide_tree = shapely.STRtree(geo[wide])
    named = lambda r: set(filter(None, (norm(x) for x in r[1:4])))
    cities = [(i, nodes[i], named(nodes[i])) for i in sorted((i for i, r in enumerate(nodes) if r[0] == 'city' and r[5] >= grandes.PEUPLEE), key=lambda i: -people(nodes[i]))]
    todo = grandes.reperer(main.trame, cities, wide_tree, wide, taken, geo, lv, km2, wd, same)
    main.aires = (wide_tree, wide, geo, lv, rep, km2)
    with multiprocessing.get_context('fork').Pool(os.cpu_count()) as pool:
        jobs = {i: pool.apply_async(reunir, ((nodes[i], people(nodes[i]), top, level),)) for i, top, level in todo if isinstance(level, int)}
        found = {i: j.get() for i, j in jobs.items()}
    found.update({i: list(level) for i, top, level in todo if isinstance(level, tuple)})   # morceaux déjà désignés
    members, bilan, fresh, extra = {}, [], [], collections.defaultdict(list)
    def cells_of(shape):
        a, b, c, d = shape.bounds
        return [(x, y) for x in range(math.floor(a), math.floor(c) + 1) for y in range(math.floor(b), math.floor(d) + 1)]
    def under(shape, limit):
        """Villes déjà prises, plus petites, dont le milieu est dans ce contour."""
        return [x for x in (wide[j] for j in wide_tree.query(shape, predicate='intersects')) if x in taken and km2[x] < limit and shapely.intersects(shape, rep[x])]
    for i, top, level in todo:
        node, spot = nodes[i], shapely.Point(nodes[i][6], nodes[i][7])
        if any(shapely.intersects(g, spot) for _, g in extra[math.floor(spot.x), math.floor(spot.y)]):
            continue   # déjà un quartier d'une plus grande ville
        region = top in taken and km2[top] > grandes.ENTIERE   # la région qui porte le nom de la ville (grandes.py)
        if region and (not found.get(i) or people(node) / max(sum(km2[x] for x in found[i]), 1) > grandes.SERREE):
            taken.pop(top)   # pas de morceaux pour la dessiner : son bâti
            bilan.append([node[2] or node[3] or node[1], people(node), iso[where[i]] if where[i] >= 0 else '', 'bâti', 0])
            continue
        if level is None:
            gone, shape, km = under(geo[top], km2[top]), geo[top], float(km2[top])
            for x in gone: taken.pop(x)
            taken[top] = 'entière'; called[top] = (people(node), node[2] or node[3] or node[1])
        else:
            keep = found[i]
            if not keep:
                continue
            shape = grandes.rassembler(shapely.union_all(geo[np.array(keep)]))
            for x in {*under(shape, 1e9), *keep, *([top] if region else [])}: taken.pop(x, None)
            x = n + len(members)
            members[x] = (i, top, keep)
            km = shape.area * 111.32 * 110.57 * math.cos(math.radians(spot.y))
            called[x] = (people(node), node[2] or node[3] or node[1])
            taken[x] = 'réunie'
            fresh.append((x, shape, km))
        for cell in cells_of(shape): extra[cell].append((i, shape))
        bilan.append([node[2] or node[3] or node[1], people(node), iso[where[i]] if where[i] >= 0 else '', 'entière' if level is None else len(found[i]), round(km)])
    # Une ville réunie se range à la suite des territoires, avec le niveau et le nom de celui du dessus.
    if fresh:
        geo = np.concatenate([geo, np.array([f[1] for f in fresh] + [None], dtype=object)[:-1]])
        lv = np.concatenate([lv, [lv[members[f[0]][1]] for f in fresh]])
        km2 = np.concatenate([km2, [f[2] for f in fresh]])
        rep = np.concatenate([rep, shapely.point_on_surface(geo[n:])])
        country = np.concatenate([country, np.array([country[members[f[0]][2][0]] for f in fresh], dtype=object)])
        for f in fresh:
            top = members[f[0]][1]
            ids.append(None); names.append(names[top]); wd.append(None); iso.append(None)
    say('grandes villes', len(bilan))
    # Lieux habités hors de toute ville : leur bâti, sans mordre sur les villes ni sur les lieux déjà posés.
    have = np.array(list(taken))
    # Europe, règle d : une ville prise par son niveau porte le nom de son lieu le plus peuplé, si elle porte déjà ce nom.
    towns = np.array([i for i, r in enumerate(nodes) if r[0] in ('city', 'town') and where[i] >= 0 and iso[where[i]] in europe])
    plain = np.array([x for x in have if x < n and x not in called and country[x] in europe])
    first = {}
    if len(towns) and len(plain):
        for a, b in zip(*shapely.STRtree(npts[towns]).query(geo[plain], predicate='intersects')):
            if plain[a] not in first or people(nodes[towns[b]]) > people(nodes[first[plain[a]]]):
                first[plain[a]] = towns[b]
    renamed = 0
    for x, i in first.items():
        r = nodes[i]
        if any(porte_le_nom(t, v) for t in names[x] if t for v in r[1:4] if v):
            called[x] = (people(r), r[2] or r[3] or r[1]); renamed += 1
    say('villes renommées', renamed)
    cover = shapely.STRtree(geo[have])
    out_of = np.ones(len(nodes), bool)
    out_of[np.unique(cover.query(npts, predicate='intersects')[0])] = False
    free = sorted(np.nonzero(out_of & (where >= 0))[0], key=lambda i: -people(nodes[i]))
    free = [i for i in free if abs(nodes[i][7]) <= 80 and abs(nodes[i][6]) <= 179.5]
    say('lieux sans limite', len(free))
    circles, grid, ronds = [], collections.defaultdict(list), set()
    turn = np.linspace(0, 2 * np.pi, 49)[:-1]
    size_of = lambda i: max(2.5, min(20, 1.6 * math.sqrt(people(nodes[i]) / 4000 / math.pi)))
    def around(x, y):
        cell = (int(x // .5), int(y // .5))
        return [circles[c] for a in range(-1, 2) for b in range(-1, 2) for c in grid.get((cell[0] + a, cell[1] + b), ())]
    covered = lambda i: any(shapely.contains(q[1], shapely.Point(nodes[i][6], nodes[i][7])) for q in around(nodes[i][6], nodes[i][7]))
    # Par vagues, des plus peuplés aux plus petits : les banlieues déjà prises ne sont pas redessinées.
    with multiprocessing.get_context('fork').Pool(os.cpu_count()) as pool:
        start, wave = 0, 500
        while start < len(free):
            todo = [i for i in free[start:start + wave] if not covered(i)]
            start += wave; wave = min(wave * 2, 60000)
            shapes = pool.imap(dessiner, [(nodes[i][6], nodes[i][7], size_of(i)) for i in todo], chunksize=16)
            for i, g in zip(todo, shapes):
                x, y = nodes[i][6], nodes[i][7]
                if covered(i):
                    continue
                if g is None:
                    radius = size_of(i) / 111.0
                    k = math.cos(math.radians(y))
                    g = shapely.Polygon(np.stack([x + radius / k * np.cos(turn), y + radius * np.sin(turn)], 1))
                    ronds.add(i)
                cut = [q[1] for q in around(x, y) if g.intersects(q[1])] + [geo[have[j]] for j in cover.query(g, predicate='intersects')]
                if cut:
                    # Une ville voisine peut couper le lieu en deux : il garde son plus grand morceau.
                    g = g.difference(shapely.union_all(cut))
                    g = max((q for q in getattr(g, 'geoms', [g]) if q.geom_type == 'Polygon' and not q.is_empty), key=lambda q: q.area, default=None)
                    if g is None or g.area * 111.32 * 110.57 * math.cos(math.radians(y)) < .2:
                        continue
                a, b, c, d = g.bounds
                for gx in range(int(a // .5), int(c // .5) + 1):
                    for gy in range(int(b // .5), int(d // .5) + 1):
                        grid[gx, gy].append(len(circles))
                circles.append((i, g))
    say('cercles restants', sum(i in ronds for i, _ in circles))
    say('lieux dessinés', len(circles))

    # Département et région de chaque ville : les territoires qui la contiennent.
    anc = np.array([i for i in range(n) if 3 <= lv[i] <= 9])
    at_tree = shapely.STRtree(geo[anc])
    spots = np.concatenate([rep[have], npts[[c[0] for c in circles]]]) if circles else rep[have]
    above = collections.defaultdict(list)
    for i, j in zip(*at_tree.query(spots, predicate='intersects')):
        above[i].append(anc[j])
    label = lambda x: names[x][1] or names[x][2] or names[x][0] or ''
    def parents(k, c, own):
        up = sorted((x for x in above[k] if x != own and names[x][0] and (own is None or (lv[x] <= lv[own] and km2[x] > .999 * km2[own]))), key=lambda x: (lv[x], -km2[x]))
        if c in known:
            all_ = up + ([own] if own is not None else [])
            d = [x for x in all_ if lv[x] in known[c]['dept']] or [x for x in all_ if lv[x] in known[c]['region']]
            d = next((x for x in all_ if ids[x] in conf['departements_designes']), d[-1] if d else own)
            r = [x for x in all_ if d is not None and lv[x] in known[c]['region'] and lv[x] <= lv[d]]
            r = r[-1] if r else d
        else:
            up = [x for x in up if lv[x] >= 4] or up   # les grandes régions statistiques (niveau 3) ne parlent à personne
            r = up[0] if up else own
            d = up[1] if len(up) > 1 else r
        return d, r

    # Découpages de chaque ville (tous niveaux sous le sien) ; Runcover choisit ensuite lequel afficher.
    parts = collections.defaultdict(list)
    fine = np.array([i for i in range(n) if 4 <= lv[i] <= 10 and names[i][0]])
    for i, j in zip(*cover.query(rep[fine], predicate='intersects')):
        x, c = fine[i], have[j]
        if x != c and lv[x] > lv[c] and km2[x] < .95 * km2[c]:
            parts[c].append(x)
    for x, (_, _, keep) in members.items():   # les districts réunis sont tous dans le découpage
        parts[x] += [y for y in keep if y not in parts[x]]
    for c in list(parts):
        ok = []
        for l, group in collections.Counter(int(lv[x]) for x in parts[c]).items():
            mine = [x for x in parts[c] if lv[x] == l]
            if group >= 2 and group <= 400 and (country[c] in europe or country[c] in semes or sum(km2[x] for x in mine) >= .25 * km2[c]):
                ok += mine
        if ok: parts[c] = ok
        else: del parts[c]
    # Europe : le découpage affiché et ses noms sont choisis ici (règles a à c).
    niveaux, surnom, refus = {}, {}, {}
    table = np.frombuffer(gzip.decompress(open(f'{source}/longueurs.bin', 'rb').read()), dtype='<u4').reshape(-1, 2)
    for c in (c for c in have if country[c] in europe or country[c] in semes):
        zone = geo[c]
        ps = [x for x in parts.get(c, ()) if zone.contains(shapely.point_on_surface(geo[x])) and geo[x].area < .9 * zone.area]
        if len(ps) > 1:   # noyé dans ses voisins du même niveau : écarté, du plus petit au plus grand
            arr = np.array(ps); touch = collections.defaultdict(list)
            for i, j in zip(*shapely.STRtree(geo[arr]).query(geo[arr], predicate='intersects')):
                if i != j and lv[arr[i]] == lv[arr[j]]: touch[arr[i]].append(arr[j])
            gone = set()
            for x in sorted(ps, key=lambda x: geo[x].area):
                others = [geo[y] for y in touch[x] if y not in gone]
                if others and geo[x].intersection(shapely.union_all(others)).area >= .9 * geo[x].area:
                    gone.add(x)
            ps = [x for x in ps if x not in gone]
        good = []
        for l in sorted({int(lv[x]) for x in ps}):
            mine = [x for x in ps if lv[x] == l]
            if len(mine) >= 2 and couverture(zone, [geo[x] for x in mine], table) >= .75:
                if tranches([names[x][0] for x in mine]) > .5:   # découpage électoral ou statistique : des tranches de lieux
                    refus[c, l] = 'tranches'
                elif len(mine) > 30 and numerotation([names[x][0] for x in mine]) > .5:   # « Ward 1 » à « Ward 195 »
                    refus[c, l] = 'numéros'
                elif sum((ids[x], l) in lieudit for x in mine) > .5 * len(mine):   # terres nommées, pas des quartiers
                    refus[c, l] = 'lieux-dits'
                elif plus_grande_part(zone, [geo[x] for x in mine], table) <= .5:   # un quartier ne peut pas être la ville
                    good.append(l)
        for a, b in zip(good, good[1:]):   # deux niveaux qui découpent la ville pareil : le plus bas, plus proche de l'usage
            A, B = [geo[x] for x in ps if lv[x] == a], [geo[x] for x in ps if lv[x] == b]
            if len(A) == len(B) and all(max(g.intersection(h).area / g.union(h).area for h in B) >= .9 for g in A):
                refus[c, a] = 'doublon'
        good = [l for l in good if refus.get((c, l)) != 'doublon']
        niveaux[c] = good[:1] + good[-1:] if len(good) > 1 else good
        keep = []
        for l in niveaux[c]:
            mine = [x for x in ps if lv[x] == l]
            if country[c] in europe:
                raw = [(names[x][0], {**latn.get((ids[x], l), {}), 'en': names[x][2]}) for x in mine]
                for x, nom in zip(mine, sans_mot_commun(langue(raw))):
                    surnom[c, x] = nom
            keep += mine
        if keep: parts[c] = keep
        else: parts.pop(c, None)
    say('découpages d\'Europe', [len(niveaux), sum(1 for v in niveaux.values() if v), dict(collections.Counter(refus.values()))])
    # Pays « points » : les villes restées sans quartiers prennent les grands quartiers posés comme points.
    semis, semis_bati = {}, {}
    if semes:
        rows = db.execute(f"""SELECT id, name, (bbox.xmin + bbox.xmax) / 2, (bbox.ymin + bbox.ymax) / 2, names['en'] FROM '{source}/lieux.parquet'
          WHERE type = 'node' AND place IN ('suburb', 'quarter') AND name IS NOT NULL AND bbox.xmin IS NOT NULL""").fetchall()
        bare = np.array([c for c in have if country[c] in semes and not niveaux.get(c)])
        inside = collections.defaultdict(list)
        if rows and len(bare):
            for a, b in zip(*shapely.STRtree(shapely.points([(q[2], q[3]) for q in rows])).query(geo[bare], predicate='intersects')):
                inside[bare[a]].append(b)
        def choisis(zone, found, pays):
            seen, keep = set(), []
            for j in sorted(found, key=lambda j: rows[j][0]):   # un seul point par nom et par endroit
                key, spot = norm(rows[j][1]), (round(rows[j][2], 5), round(rows[j][3], 5))
                if key and key not in seen and spot not in seen:
                    seen |= {key, spot}; keep.append(rows[j])
            # Réservé aux villes d'au moins 300 km de rues : en dessous, ces points sont des résidences ou des
            # lieux-dits groupés, qui se partageraient la commune n'importe comment.
            if len(keep) >= 3 and longueur({-1: zone}, table)[-1] >= 300:
                cells = shapely.voronoi_polygons(shapely.MultiPoint([(q[2], q[3]) for q in keep]), extend_to=zone.envelope).geoms
                if plus_grande_part(zone, [v.intersection(zone) for v in cells], table) <= .5:
                    if pays in europe:   # même règle de langue que pour les découpages officiels
                        keep = [(q[0], nom, q[2], q[3]) for q, nom in zip(keep, langue([(q[1], {'en': q[4]}) for q in keep]))]
                    return keep
        for c, found in inside.items():
            keep = choisis(geo[c], found, country[c])
            if keep:
                semis[c] = keep; niveaux[c] = [10]
        # Les villes sans contour officiel, dessinées par leur bâti, suivent la même règle.
        libres = [k for k, (i, g) in enumerate(circles) if iso[where[i]] in semes and i not in ronds]
        if rows and libres:
            dedans = collections.defaultdict(list)
            for a, b in zip(*shapely.STRtree(shapely.points([(q[2], q[3]) for q in rows])).query(np.array([circles[k][1] for k in libres], dtype=object), predicate='intersects')):
                dedans[libres[a]].append(b)
            for k, found in dedans.items():
                keep = choisis(circles[k][1], found, iso[where[circles[k][0]]])
                if keep:
                    semis_bati[k] = keep
    say('villes à points', [len(semis), len(semis_bati)])
    need = {ids[x] for x in have if x < n} | {ids[x] for p in parts.values() for x in p} | {ids[x] for _, _, keep in members.values() for x in keep}
    say('découpages', len(parts))

    # Contours précis (3 m) des seuls territoires retenus.
    exact = {}
    db.execute('CREATE TABLE need(id BIGINT)')
    db.execute('INSERT INTO need SELECT unnest(?)', [[int(x) for x in need]])
    for f in files:
        cur = db.execute(f"SELECT c.id, ST_AsWKB(ST_SimplifyPreserveTopology(c.geometry, 0.00003)) FROM '{f}' c JOIN need USING (id)")
        while rows := cur.fetchmany(5000):
            for r, g in zip(rows, shapely.from_wkb([bytes(r[1]) for r in rows])):
                exact[r[0]] = gzip.compress(json.dumps(packed(g if g.is_valid else shapely.make_valid(g)), separators=(',', ':')).encode(), 1)
    say('contours précis', len(exact))
    shape = lambda i: json.loads(gzip.decompress(exact[i])) if i in exact else []
    def joined(keep):
        """Réunion des contours précis ; les fentes de quelques mètres entre voisins se referment."""
        g = shapely.union_all([unpacked(shape(ids[x])) for x in keep]).buffer(.0002, join_style='mitre').buffer(-.0002, join_style='mitre')
        return packed(shapely.simplify(grandes.rassembler(g), .00003))

    # Écriture : un fichier par région z5. Les fiches d'abord, puis, par bloc z9, la liste des villes qui le touchent.
    out, refs = {}, collections.defaultdict(lambda: collections.defaultdict(list))
    os.makedirs('villes', exist_ok=True)
    def write(rec, bounds, spot, area):
        x5, y5 = tile(spot.x, spot.y, 5)
        if (x5, y5) not in out:
            out[x5, y5] = open(f'villes/{x5}-{y5}.tmp', 'wb')
        f = out[x5, y5]
        blob = gzip.compress(json.dumps(rec, ensure_ascii=False, separators=(',', ':')).encode(), 9)
        ref = [rec['code'], *[round(v, 5) for v in bounds], round(area, 1), x5, y5, f.tell(), len(blob)]
        f.write(blob)
        a, b = tile(bounds[0], bounds[3], 9), tile(bounds[2], bounds[1], 9)
        for bx in range(a[0], b[0] + 1):
            for by_ in range(a[1], b[1] + 1):
                refs[bx >> 4, by_ >> 4][bx, by_].append(ref)
    done, kinds, above_of = 0, collections.Counter(), collections.defaultdict(lambda: ({}, {}))
    for k, x in enumerate(have):
        c = country[x]
        if not c:
            continue
        d, r = parents(k, c, x)
        d, r = (members[v][1] if v in members else v for v in (d, r))   # une ville réunie n'a pas de numéro officiel : celui du dessus
        g = joined(members[x][2]) if x in members else shape(ids[x])
        if not g:
            continue
        own_id = f'n{nodes[members[x][0]][8]}' if x in members else ids[x]
        rec = {'code': f'{c}{own_id}', 'iso': c, 'pays': country_name.get(c, c), 'nom': called[x][1] if x in called else label(x), 'niveau': int(lv[x]), 'osm': None if x in members else int(ids[x]), 'km2': round(float(km2[x]), 1), 'regle': taken[x],
               'dept': [f'{c}-{ids[d]}', label(d)], 'region': label(r), 'contour': g,
               'morceaux': [[int(ids[p]), int(lv[p]), surnom.get((x, p), label(p)), shape(ids[p])] for p in parts.get(x, ())]}
        if x in niveaux: rec['niveaux'] = niveaux[x]
        if x in semis:
            rec['morceaux'] += cellules(unpacked(g), semis[x])
        above_of[c][0][rec['dept'][0]] = d; above_of[c][1].setdefault(rec['region'], set()).add(r)
        write(rec, geo[x].buffer(.0006).bounds, rep[x], float(km2[x])); done += 1; kinds[taken[x]] += 1
    for k, (i, g) in enumerate(circles):
        r = nodes[i]
        c = iso[where[i]]
        d, up = parents(len(have) + k, c, None)
        area = g.area * 111.32 * 110.57 * math.cos(math.radians(r[7]))
        nom = r[2] or r[3] or r[1]
        code = f'{c}n{r[8]}'
        rec = {'code': code, 'iso': c, 'pays': country_name.get(c, c), 'nom': nom, 'niveau': 0, 'osm': None, 'km2': round(area, 1), 'regle': 'cercle' if i in ronds else 'bâti',
               'dept': [f'{c}-{ids[d]}', label(d)] if d is not None else [f'{c}-0', country_name.get(c, c)], 'region': label(up) if up is not None else country_name.get(c, c),
               'contour': packed(g), 'morceaux': []}
        if k in semis_bati:
            rec['niveaux'] = [10]; rec['morceaux'] = cellules(g, semis_bati[k])
        if d is not None: above_of[c][0][rec['dept'][0]] = d
        if up is not None: above_of[c][1].setdefault(rec['region'], set()).add(up)
        write(rec, g.bounds, shapely.Point(r[6], r[7]), area); kinds[rec['regle']] += 1
    for f in out.values(): f.close()
    say('fiches', dict(kinds))
    for (x5, y5) in set(refs) | set(out):
        body, blocks = b'', []
        size = os.path.getsize(f'villes/{x5}-{y5}.tmp') if (x5, y5) in out else 0
        for (bx, by_), l in sorted(refs[x5, y5].items()):
            z = gzip.compress(json.dumps(sorted(l, key=lambda r: r[5]), separators=(',', ':')).encode(), 9)
            blocks.append([bx, by_, size + len(body), len(z)]); body += z
        head = gzip.compress(json.dumps({'v': 1, 'z': 5, 'x': x5, 'y': y5, 'publication': TAG, 'blocs': blocks}, separators=(',', ':')).encode(), 9)
        with open(f'villes/villes-{x5}-{y5}.rcv', 'wb') as o:
            o.write(b'RCV1' + struct.pack('<I', len(head)) + head)
            if size:
                with open(f'villes/{x5}-{y5}.tmp', 'rb') as i:
                    while b := i.read(1 << 22): o.write(b)
            o.write(body)
        if size: os.remove(f'villes/{x5}-{y5}.tmp')
    say('fichiers', len(set(refs) | set(out)))

    # Kilomètres de rues de chaque pays, région et département (« totaux.rct »).
    table = np.frombuffer(gzip.decompress(open(f'{source}/longueurs.bin', 'rb').read()), dtype='<u4').reshape(-1, 2)
    wanted = {int(x) for d, r in above_of.values() for x in [*d.values(), *(v for l in r.values() for v in l)]} | {int(x) for x in [*more, *own]}
    km = longueur({x: geo[x] for x in wanted}, table)
    index, body = {}, b''
    for c, (d, r) in sorted(above_of.items()):
        whole = [km[int(x)] for x in own if iso[x] == c]
        rec = {'pays': country_name.get(c, c), 'km': round(max(whole) if whole else sum(km[int(x)] for x in more if iso[x] == c)),
               'regions': [[label(max(l, key=lambda x: km[int(x)])), names[max(l, key=lambda x: km[int(x)])][0], round(max(km[int(x)] for x in l))] for l in r.values()],
               'depts': [[k, label(x), names[x][0], round(km[int(x)])] for k, x in d.items()]}
        z = gzip.compress(json.dumps(rec, ensure_ascii=False, separators=(',', ':')).encode(), 9)
        index[c] = [len(body), len(z)]; body += z
    head = gzip.compress(json.dumps({'v': 1, 'blocs': [], 'pays': index}, separators=(',', ':')).encode(), 9)
    open('villes/totaux.rct', 'wb').write(b'RCT1' + struct.pack('<I', len(head)) + head + body)
    say('totaux', [len(index), round(table[:, 1].sum(dtype=np.float64) / 1000)])

    # Contrôle : la ville trouvée pour chacun des 924 points d'essai.
    pts = json.load(open(f'{HERE}/points.json'))
    pp = shapely.points([(p[5], p[4]) for p in pts])
    hit = collections.defaultdict(list)
    for i, j in zip(*cover.query(pp, predicate='intersects')): hit[i].append(have[j])
    ci = shapely.STRtree([c[1] for c in circles]) if circles else None
    inc = collections.defaultdict(list)
    if ci is not None:
        for i, j in zip(*ci.query(pp, predicate='intersects')): inc[i].append(circles[j])
    res = []
    for i, p in enumerate(pts):
        if hit[i]:
            x = min(hit[i], key=lambda x: km2[x]); res.append([p[0], taken[x], [int(ids[x] or 0), int(lv[x]), label(x), round(float(km2[x]), 1)], len(parts.get(x, ()))])
        elif inc[i]:
            j, g = inc[i][0]; res.append([p[0], 'cercle' if j in ronds else 'bâti', [None, 0, nodes[j][2] or nodes[j][1], round(g.area * 12300 * math.cos(math.radians(p[4])), 1)], 0])
        else: res.append([p[0], None, None, 0])
    # Contrôle des quartiers : ville, niveaux retenus et noms pour les points d'essai d'Europe (et quelques autres).
    quartiers = []
    ronde = shapely.STRtree([g for _, g in circles]) if circles else None
    for nom, la, lo in json.load(open(f'{HERE}/europe-essai.json')):
        inside = [have[j] for j in cover.query(shapely.Point(lo, la), predicate='intersects')]
        if not inside:   # pas de ville à contour officiel ici : celle que la copie a dessinée par son bâti, s'il y en a une
            ks = [int(k) for k in ronde.query(shapely.Point(lo, la), predicate='intersects')] if ronde is not None else []
            if not ks:
                quartiers.append([nom, None]); continue
            k = min(ks, key=lambda k: circles[k][1].area); r = nodes[circles[k][0]]
            pts = sorted(q[1] for q in semis_bati.get(k, ()))
            quartiers.append([nom, r[2] or r[3] or r[1], [10] if pts else [], {10: pts} if pts else {}]); continue
        x = min(inside, key=lambda x: km2[x]); by_level = collections.defaultdict(list)
        for p in parts.get(x, ()): by_level[int(lv[p])].append(surnom.get((x, p), label(p)))
        if x in semis: by_level[10] = [q[1] for q in semis[x]]
        quartiers.append([nom, called[x][1] if x in called else label(x), niveaux.get(x), {l: sorted(v) for l, v in by_level.items()}])
    json.dump({'essai': res, 'niveaux': auto, 'journal': log, 'grandes': bilan, 'quartiers': quartiers}, open('villes-essai.json', 'w'), ensure_ascii=False)

if __name__ == '__main__':
    main(sys.argv[1])
