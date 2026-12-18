// Îlots d'une ville au format 2 : les faces fermées par les rues normales (et la limite de la
// commune). Un îlot se dévoile quand 95 % des tranches de rues qui le bordent sont débloquées.
// Ajouté au fichier : blocks = [[id, nombre de tranches, [rue, début, fin, rue, début, fin…], [[x, y…] par anneau, en dm]]]
import GeometryFactory from 'jsts/org/locationtech/jts/geom/GeometryFactory.js';
import Coordinate from 'jsts/org/locationtech/jts/geom/Coordinate.js';
import UnaryUnionOp from 'jsts/org/locationtech/jts/operation/union/UnaryUnionOp.js';
import Polygonizer from 'jsts/org/locationtech/jts/operation/polygonize/Polygonizer.js';
import DouglasPeuckerSimplifier from 'jsts/org/locationtech/jts/simplify/DouglasPeuckerSimplifier.js';
import { binsOf, scale } from './city2.mjs';

const MIN_AREA_M2 = 400, EDGE_M = 1.5, MIN_BINS = 1, CELL = 50;
const gf = new GeometryFactory();

const inRing = (ring, x, y) => {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
};

// boundary : anneaux [[lon, lat]…] de la commune (le premier de chaque polygone est l'extérieur), ou null.
export function addBlocks(file, boundary) {
  const { kx, ky } = scale(file.lat0);
  const zone = boundary ? boundary.map((ring) => ring.map(([lo, la]) => [(lo - file.lon0) * kx, (la - file.lat0) * ky])) : null;
  const lines = [];
  const normals = file.segments.filter((s) => s[5] === 0);
  for (const s of normals) {
    const c = [];
    for (let i = 0; i < s[4].length; i += 2) c.push(new Coordinate(s[4][i] / 1000, s[4][i + 1] / 1000));
    lines.push(gf.createLineString(c));
  }
  if (zone) for (const ring of zone) lines.push(gf.createLineString(ring.map(([x, y]) => new Coordinate(x, y))));
  const noded = UnaryUnionOp.union(gf.createMultiLineString(lines));
  const pz = new Polygonizer();
  pz.add(noded);
  // Tranches des rues normales, rangées en grille.
  const grid = new Map();
  const perSeg = new Map();
  for (const s of normals) {
    const bins = binsOf(s[4]);
    perSeg.set(s[0], bins);
    bins.forEach((b, i) => {
      const key = Math.floor(b[0] / CELL) + ':' + Math.floor(b[1] / CELL);
      let c = grid.get(key);
      if (!c) grid.set(key, (c = []));
      c.push([s[0], i, b[0], b[1]]);
    });
  }
  const blocks = [];
  const counter = new Map();
  for (const poly of pz.getPolygons().toArray()) {
    if (poly.getArea() < MIN_AREA_M2) continue;
    // Anneaux d'origine (pour mesurer la distance des tranches au bord).
    const rings = [];
    const ringOf = (ls) => ls.getCoordinates().map((c) => [c.x, c.y]);
    rings.push(ringOf(poly.getExteriorRing()));
    for (let i = 0; i < poly.getNumInteriorRing(); i++) rings.push(ringOf(poly.getInteriorRingN(i)));
    const env = poly.getEnvelopeInternal();
    if (zone) {
      // Un point sûr à l'intérieur de l'îlot : milieu de la première traversée d'une horizontale.
      const y0 = (env.getMinY() + env.getMaxY()) / 2 + 0.0137;
      const xs = [];
      for (const ring of rings)
        for (let i = 1; i < ring.length; i++) {
          const [ax, ay] = ring[i - 1], [bx, by] = ring[i];
          if (ay > y0 !== by > y0) xs.push(ax + ((y0 - ay) * (bx - ax)) / (by - ay));
        }
      xs.sort((p, q) => p - q);
      if (xs.length < 2) continue;
      const x0 = (xs[0] + xs[1]) / 2;
      // dans la commune : à l'intérieur d'un nombre impair d'anneaux
      let n = 0;
      for (const ring of zone) if (inRing(ring, x0, y0)) n++;
      if (n % 2 === 0) continue;
    }
    const hit = new Map(); // rue -> tranches
    for (let gx = Math.floor((env.getMinX() - EDGE_M) / CELL); gx <= Math.floor((env.getMaxX() + EDGE_M) / CELL); gx++)
      for (let gy = Math.floor((env.getMinY() - EDGE_M) / CELL); gy <= Math.floor((env.getMaxY() + EDGE_M) / CELL); gy++) {
        const cell = grid.get(gx + ':' + gy);
        if (!cell) continue;
        for (const [sid, bi, x, y] of cell) {
          if (x < env.getMinX() - EDGE_M || x > env.getMaxX() + EDGE_M || y < env.getMinY() - EDGE_M || y > env.getMaxY() + EDGE_M) continue;
          let near = false;
          for (const ring of rings) {
            for (let i = 1; i < ring.length && !near; i++) {
              const [ax, ay] = ring[i - 1], [bx, by] = ring[i];
              const dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
              const t = l2 ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / l2)) : 0;
              if (Math.hypot(x - (ax + t * dx), y - (ay + t * dy)) <= EDGE_M) near = true;
            }
            if (near) break;
          }
          if (!near) continue;
          let l = hit.get(sid);
          if (!l) hit.set(sid, (l = []));
          l.push(bi);
        }
      }
    let count = 0;
    const edges = [];
    const ids = [...hit.keys()].sort((a, b) => a - b);
    for (const sid of ids) {
      const l = hit.get(sid).sort((a, b) => a - b);
      count += l.length;
      let start = l[0], prev = l[0];
      for (let i = 1; i <= l.length; i++) {
        if (i < l.length && l[i] === prev + 1) { prev = l[i]; continue; }
        edges.push(sid, start, prev);
        if (i < l.length) { start = l[i]; prev = l[i]; }
      }
    }
    if (count < MIN_BINS) continue; // îlot sans rue autour (bord de commune) : jamais dévoilable
    const simple = DouglasPeuckerSimplifier.simplify(poly, 2);
    const out = [];
    const polys = simple.getGeometryType() === 'Polygon' ? [simple] : [];
    if (!polys.length || simple.isEmpty()) continue;
    const dm = (ls) => { const a = []; for (const c of ls.getCoordinates()) a.push(Math.round(c.x * 10), Math.round(c.y * 10)); return a; };
    out.push(dm(simple.getExteriorRing()));
    for (let i = 0; i < simple.getNumInteriorRing(); i++) out.push(dm(simple.getInteriorRingN(i)));
    const k = counter.get(ids[0]) ?? 0;
    counter.set(ids[0], k + 1);
    blocks.push([ids[0] * 64 + (k % 64), count, edges, out]);
  }
  file.blocks = blocks;
  return blocks.length;
}
