"""Grandes villes que la carte officielle coupe en morceaux (Londres, Tokyo, Pékin…) : la ville au-dessus
passe devant ses arrondissements. Une seule règle, partout, sans liste de villes :
  - la ville centre porte un autre nom que la grande ville, et un territoire au-dessus porte le bon ;
  - assez petit, ce territoire est la ville ; s'il couvre toute une province, la ville est la réunion de
    ses districts en pleine ville, de proche en proche depuis le centre ;
  - un territoire qui ne porte qu'une partie du nom et ne peut pas contenir la ville (plus de 20 000 habitants
    au km²) en est un morceau : la ville est la réunion de ses voisins de même niveau qui portent aussi son nom
    (« Ibadan North », « Ibadan South West »…), dans le même territoire au-dessus et en pleine ville ; à défaut,
    celle des morceaux en pleine ville du territoire au-dessus qui porte son nom (Kano, Amman, Lagos) ;
  - un territoire de plus de 3 000 km² qui porte le nom d'une grande ville est sa région, pas la ville (gouvernorat
    de Médine, émirat de Dubaï, district de Lilongwe) : la ville est la réunion de ses morceaux en pleine ville ;
    s'il n'y a pas de morceaux capables de la contenir, la région n'est plus une ville et la ville est dessinée
    par son bâti, comme partout où aucune limite n'existe."""
import collections, math
import numpy as np, shapely
from formes import urbain

ENTIERE = 3000      # km² : au plus, pour prendre le territoire entier
PLEIN = .35         # part de ses rues en pleine ville : au moins, pour être pris en entier
MIN = 8
PEUPLEE = 200000   # habitants : au moins, pour être une grande ville
DENSITE = 4000     # habitants par km² de pleine ville : au-delà, ce n'est plus la ville
MORCEAU = 2500     # km² : au plus, pour un morceau de ville, si le pays en trace de plus petits
SERREE = 20000     # habitants par km² : au-delà, le territoire ne peut pas contenir la ville, c'en est un morceau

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

        def freres(x):
            """Les voisins de même niveau qui portent aussi le nom de la ville, dans le même territoire au-dessus
            et en pleine ville, de proche en proche : les autres morceaux de la ville."""
            above = next((y for y in around if lv[y] < lv[x] and km2[y] > km2[x]), None)
            seuil = max(.2, .55 * urbain(trame, geo[x])[0])
            keep, edge = {x}, {x}
            while edge:
                zone = shapely.union_all([geo[y] for y in edge]).buffer(.002)
                edge = set()
                for y in (use[j] for j in tree.query(zone, predicate='intersects')):
                    if y in keep or lv[y] != lv[x] or not same(y, node, mine):
                        continue
                    if (above is None or shapely.intersects(geo[above], shapely.point_on_surface(geo[y]))) and urbain(trame, geo[y])[0] >= seuil:
                        edge.add(y)
                keep |= edge
            return above, tuple(sorted(int(y) for y in keep))
        if match[now] and km2[now] > ENTIERE:
            # Le gouvernorat de Médine, l'émirat de Dubaï, le district de Lilongwe : la région qui porte le nom
            # de la ville n'est pas la ville. Ses morceaux en pleine ville, ou son bâti s'il n'y en a pas.
            chain = [x for x in around if lv[x] > lv[now] and km2[x] < .9 * km2[now]]
            out.append((i, now, int(min([lv[x] for x in chain if km2[x] <= MORCEAU] or [lv[x] for x in chain])) if chain else 'bâti'))
            continue
        if match[now] >= 2:
            continue
        good = [x for x in around if match[x] and km2[x] >= MIN and km2[x] > km2[now] and lv[x] > 2]
        if match[now] == 1:
            # « Jakarta centre », « Alger-Centre » : un bout de la ville, pas la ville.
            morceau = node[5] / max(km2[now], 1) > SERREE and not any(match[x] == 3 for x in good)
            if morceau:
                # « Ibadan South West », « Lahore City Tehsil » : la ville ne tient pas dedans.
                above, keep = freres(now)
                # Réunis, ils doivent pouvoir la contenir ; sinon le territoire au-dessus qui porte son nom (Lagos).
                large = node[5] / sum(km2[x] for x in keep) <= SERREE or not any(match[x] >= 2 for x in good)
                if len(keep) > 1 and large:
                    out.append((i, above if above is not None else now, keep)); continue
            # Sinon le territoire au-dessus : celui du même identifiant, ou celui du même nom si le bout est minuscule
            # ou ne peut pas contenir la ville.
            good = [x for x in good if ((match[x] == 3 and km2[now] < .15 * km2[x]) or (match[x] >= 2 and (km2[now] < MIN or morceau)))]
        if not good:
            continue
        top = max(good, key=lambda x: (match[x], -km2[x]))
        if match[top] == 1:
            # « Nouakchott-Ouest » : le territoire au-dessus n'est lui-même qu'un morceau s'il a des frères.
            above, keep = freres(top)
            if len(keep) > 1:
                out.append((i, above if above is not None else top, keep)); continue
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
