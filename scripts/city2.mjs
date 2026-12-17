// Fabrique le fichier « format 2 » d'une ville à partir des rues lues sur le serveur.
// Coordonnées : mètres locaux autour de (lat0, lon0), valables partout dans le monde.
//   x = kx·Δlon, y = ky·Δlat (voir scale), en millimètres entiers.
// Chaque rue : [id, longueur mm, nom, [zones], [x, y…], bonus 0/1, tranches, longueur comptée mm, jumelles]
//   tranches : nombre de tranches (5 m au plus) ; longueur comptée : une avenue à plusieurs
//   chaussées ne compte qu'une fois ; jumelles : [tranche, id de l'autre chaussée, sa tranche, …].
// Mètres par degré autour de lat0, sur l'ellipsoïde WGS 84.
export function scale(lat0) {
  const rad = Math.PI / 180, a = 6378137, e2 = 0.00669437999014;
  const s2 = Math.sin(lat0 * rad) ** 2, w = 1 - e2 * s2;
  return { kx: (a / Math.sqrt(w)) * Math.cos(lat0 * rad) * rad, ky: ((a * (1 - e2)) / (w * Math.sqrt(w))) * rad };
}
export const BIN_M = 5;
export const TWIN_MAX_M = 40, TWIN_MIN_M = 4, TWIN_ALONG_M = 6, TWIN_COS = 0.82;
const CELL = 50;

export function binsOf(xy) {
  // xy en mm ; renvoie les tranches [x, y, ux, uy] en mètres
  const cum = [0];
  let tot = 0;
  for (let i = 2; i < xy.length; i += 2) {
    tot += Math.hypot(xy[i] - xy[i - 2], xy[i + 1] - xy[i - 1]) / 1000;
    cum.push(tot);
  }
  const n = Math.max(1, Math.ceil(tot / BIN_M));
  const bins = [];
  let k = 0;
  for (let b = 0; b < n; b++) {
    const d = ((b + 0.5) * tot) / n;
    while (k < cum.length - 2 && cum[k + 1] < d) k++;
    const a = 2 * k;
    const L = cum[k + 1] - cum[k] || 1;
    const t = (d - cum[k]) / L;
    const dx = (xy[a + 2] - xy[a]) / 1000, dy = (xy[a + 3] - xy[a + 1]) / 1000;
    bins.push([xy[a] / 1000 + t * dx, xy[a + 1] / 1000 + t * dy, dx / L, dy / L]);
  }
  return bins;
}

export function buildCity(head, rows) {
  const { kx, ky } = scale(head.lat0);
  const nameIdx = new Map(head.names.map((n, i) => [n, i]));
  const segs = rows.map(([id, mm, name, zones, ll, bonus]) => {
    const xy = new Array(ll.length);
    for (let i = 0; i < ll.length; i += 2) {
      xy[i] = Math.round((ll[i] / 1e7 - head.lon0) * kx * 1000);
      xy[i + 1] = Math.round((ll[i + 1] / 1e7 - head.lat0) * ky * 1000);
    }
    return { id, mm, name, zones, xy, bonus, bins: binsOf(xy), tw: null };
  });
  // Chaussées jumelles : même nom, parallèles, face à face, entre 4 et 40 m.
  const grid = new Map();
  for (const s of segs) {
    if (s.name === null) continue;
    s.bins.forEach((b, i) => {
      const key = Math.floor(b[0] / CELL) + ':' + Math.floor(b[1] / CELL);
      let c = grid.get(key);
      if (!c) grid.set(key, (c = []));
      c.push([s, i]);
    });
  }
  const pairs = new Map(); // "id:bin" -> Map("id:bin" -> [seg, bin])
  const link = (s, i, o, j) => {
    const k = s.id + ':' + i;
    let m = pairs.get(k);
    if (!m) pairs.set(k, (m = new Map()));
    m.set(o.id + ':' + j, [o, j]);
  };
  for (const s of segs) {
    if (s.name === null) continue;
    s.bins.forEach((b, i) => {
      const cx = Math.floor(b[0] / CELL), cy = Math.floor(b[1] / CELL);
      for (let gx = cx - 1; gx <= cx + 1; gx++)
        for (let gy = cy - 1; gy <= cy + 1; gy++) {
          const cell = grid.get(gx + ':' + gy);
          if (!cell) continue;
          for (const [o, j] of cell) {
            if (o === s || o.name !== s.name) continue;
            const q = o.bins[j];
            if (Math.abs(q[2] * b[2] + q[3] * b[3]) < TWIN_COS) continue;
            const dx = q[0] - b[0], dy = q[1] - b[1];
            const along = Math.abs(dx * b[2] + dy * b[3]), perp = Math.abs(-dx * b[3] + dy * b[2]);
            if (along > TWIN_ALONG_M || perp < TWIN_MIN_M || perp > TWIN_MAX_M) continue;
            link(s, i, o, j);
            link(o, j, s, i);
          }
        }
    });
  }
  const zones = {};
  let totalMm = 0, bonusMm = 0, twinMm = 0;
  const segments = segs.map((s) => {
    const n = s.bins.length;
    let w = 0;
    const tw = [];
    for (let i = 0; i < n; i++) {
      const m = pairs.get(s.id + ':' + i);
      if (!m) { w += 1; continue; }
      const lines = new Set();
      for (const [o, j] of m.values()) { lines.add(o.id); tw.push(i, o.id, j); }
      w += 1 / (1 + lines.size);
    }
    const counted = Math.round((s.mm * w) / n);
    if (s.bonus) bonusMm += counted;
    else {
      totalMm += counted;
      twinMm += s.mm - counted;
      for (const z of s.zones) zones[z] = (zones[z] ?? 0) + counted;
    }
    return [s.id, s.mm, s.name === null ? -1 : nameIdx.get(s.name), s.zones, s.xy, s.bonus, n, counted, tw];
  });
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const r of rows)
    for (let i = 0; i < r[4].length; i += 2) {
      if (r[4][i] < minX) minX = r[4][i];
      if (r[4][i] > maxX) maxX = r[4][i];
      if (r[4][i + 1] < minY) minY = r[4][i + 1];
      if (r[4][i + 1] > maxY) maxY = r[4][i + 1];
    }
  return {
    file: { v: 2, code: head.code, name: head.name, lat0: head.lat0, lon0: head.lon0, names: head.names, segments },
    stats: { segments: segments.length, total_mm: totalMm, bonus_mm: bonusMm, twin_mm: twinMm, zones },
    bbox: [minX / 1e7, minY / 1e7, maxX / 1e7, maxY / 1e7],
  };
}
