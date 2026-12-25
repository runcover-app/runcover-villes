"""Grandes villes que la carte officielle coupe en morceaux (Londres, Tokyo, Pékin…) : la ville au-dessus
passe devant ses arrondissements. Une seule règle, partout, sans liste de villes :
  - la ville centre porte un autre nom que la grande ville, et un territoire au-dessus porte le bon ;
  - assez petit, ce territoire est la ville ; s'il couvre toute une province, la ville est la réunion de
    ses districts en pleine ville, de proche en proche depuis le centre."""
import collections, math
import numpy as np, shapely
from formes import urbain

ENTIERE = 3000      # km² : au plus, pour prendre le territoire entier
PLEIN = .35         # part de ses rues en pleine ville : au moins, pour être pris en entier
MIN = 8
PEUPLEE = 200000   # habitants : au moins, pour être une grande ville
DENSITE = 4000     # habitants par km² de pleine ville : au-delà, ce n'est plus la ville
MORCEAU = 2500     # km² : au plus, pour un morceau de ville, si le pays en trace de plus petits

def reperer(trame, cities, tree, use, taken, geo, lv, km2, wd, same):
    """`cities` : [(i, nœud, noms)], du plus peuplé au moins peuplé. Rend les villes à réunir :
    (i, territoire au-dessus, niveau des morceaux ou None s'il est pris en entier)."""
    inside = collections.defaultdict(list)
    for a, b in zip(*tree.query(shapely.points([(n[6], n[7]) for _, n, _ in cities]), predicate='intersects')):
        inside[a].append(use[b])
    out = []
    for k, (i, node, mine) in enumerate(cities):
        around = sorted(inside[k], key=lambda x: km2[x])
        now = next((x for x in around if x in taken), None)
        if now is None or (node[4] and wd[now] == node[4]):
            continue
        match = {x: 3 if node[4] and wd[x] == node[4] else same(x, node, mine) for x in around}
        if match[now] >= 2:
            continue
        good = [x for x in around if match[x] and km2[x] >= MIN and km2[x] > km2[now] and lv[x] > 2]
        if match[now] == 1:
            # « Jakarta centre », « Alger-Centre » : un bout de la ville, pas la ville.
            good = [x for x in good if ((match[x] == 3 and km2[now] < .15 * km2[x]) or (match[x] >= 2 and km2[now] < MIN))]
        if not good:
            continue
        top = max(good, key=lambda x: (match[x], -km2[x]))
        chain = [x for x in around if lv[x] > lv[top] and km2[x] < .9 * km2[top]]
        # Entier s'il est surtout en ville ; un comté de campagne, lui, se réduit à la ville qu'il contient.
        if km2[top] <= ENTIERE and (not chain or urbain(trame, geo[top])[0] >= PLEIN):
            out.append((i, top, None))
        elif chain:
            out.append((i, top, int(min([lv[x] for x in chain if km2[x] <= MORCEAU] or [lv[x] for x in chain]))))
    return out

def rayon(people):
    """Jusqu'où aller : une ville dense de cette population, avec de la marge."""
    return max(8, min(45, 1.5 * 1.6 * math.sqrt(max(people, 1) / 4000 / math.pi)))

def reunir(trame, node, people, top, level, tree, use, geo, lv, rep, km2):
    """Le morceau du centre, puis de proche en proche ceux qui le touchent et sont en pleine ville."""
    p = shapely.Point(node[6], node[7])
    k = math.cos(math.radians(node[7]))
    near = [use[j] for j in tree.query(geo[top], predicate='intersects')]
    parts = [x for x in near if lv[x] == level and km2[x] < .9 * km2[top] and shapely.intersects(geo[top], rep[x])]
    keep = {x for x in parts if shapely.intersects(geo[x], p)}
    # Loin ou non : au milieu de sa pleine ville, pas de son territoire (mer, terres détachées).
    far = lambda q: math.hypot((q[0] - p.x) * k, q[1] - p.y) * 111
    left = {x for x in parts if x not in keep}
    limit = rayon(people)
    # Tout se compare au centre : là où la carte est peu remplie, les autres districts le sont aussi.
    first = [urbain(trame, geo[x]) for x in keep] or [(1, 0, None)]
    seuil = max(.2, .55 * max(f[0] for f in first))
    room = people / DENSITE - sum(f[1] for f in first)
    edge = set(keep)
    while edge:
        zone = shapely.union_all([geo[x] for x in edge]).buffer(.02)      # 2 km : un fleuve ou un détroit ne sépare pas
        reach = [x for x in left if shapely.intersects(zone, geo[x])]
        left -= set(reach)
        edge = set()
        look = sorted((far(spot), x, share, dense) for x in reach for share, dense, spot in [urbain(trame, geo[x])] if spot)
        for d, x, share, dense in look:
            if d <= limit and dense <= room and share >= seuil:
                edge.add(x); room -= dense
        keep |= edge
    # Un morceau entouré de toutes parts en fait partie.
    whole = shapely.union_all([geo[x] for x in keep])
    whole = shapely.union_all([shapely.Polygon(q.exterior) for q in getattr(whole, 'geoms', [whole]) if q.geom_type == 'Polygon'])
    keep |= {x for x in parts if x not in keep and shapely.intersects(whole, rep[x]) and shapely.intersection(whole, geo[x]).area > .9 * geo[x].area}
    return sorted(int(x) for x in keep)

def rassembler(shape):
    """Sans les terres détachées à plus de 20 km du reste (fermes ou ports que des districts possèdent au loin)."""
    if shape.geom_type != 'MultiPolygon':
        return shape
    main, *left = sorted(shape.geoms, key=lambda q: -q.area)
    keep = [main]
    while near := [q for q in left if any(q.distance(o) <= .2 for o in keep)]:
        keep += near; left = [q for q in left if not any(q is o for o in near)]
    return shapely.MultiPolygon(keep) if len(keep) > 1 else main
