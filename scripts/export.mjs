// Exporte les communes de Runcover en fichiers compressés, depuis le serveur, avec la clé
// publique de l'app (aucune clé secrète). Chaque fichier est vérifié contre la liste de
// référence du serveur : nombre de rues, longueur totale, nombre d'îlots.
// MODE=pending (par défaut) : seulement les communes pas encore publiées, ajoutées à la
// publication existante. MODE=all : tout refaire.
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';

const URL_BASE = process.env.SUPABASE_URL ?? 'https://wwbjvoniqckdnsmzgimd.supabase.co';
const KEY = process.env.SUPABASE_PUBLISHABLE_KEY ?? 'sb_publishable_s9aQTA2YJzVxedVTWZtfnA_HRxrVTu8';
const VERSION = process.env.DATASET_VERSION ?? 'v1';
const MODE = process.env.MODE ?? 'pending';
const RELEASE = `https://github.com/${process.env.GITHUB_REPOSITORY ?? 'runcover-app/runcover-villes'}/releases/download/${VERSION}`;
const OUT = 'dist';
const PAGE = 2000;

async function rpc(name, body) {
  let lastError;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      const res = await fetch(`${URL_BASE}/rest/v1/rpc/${name}`, {
        method: 'POST',
        headers: { apikey: KEY, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(60000),
      });
      if (!res.ok) throw new Error(`${name} ${res.status} ${(await res.text()).slice(0, 200)}`);
      return await res.json();
    } catch (error) {
      lastError = error;
      await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
    }
  }
  throw lastError;
}

async function pages(name, code) {
  const all = [];
  let after = 0;
  for (;;) {
    const rows = await rpc(name, { p_code: code, p_after: after, p_limit: PAGE });
    all.push(...rows);
    if (rows.length < PAGE) return all;
    after = rows[rows.length - 1][0];
  }
}

mkdirSync(OUT, { recursive: true });
const list = await rpc(MODE === 'all' ? 'city_export_list' : 'city_export_pending', {});
if (list.length === 0) {
  console.log('Aucune commune à publier.');
  process.exit(0);
}

// En ajout : on repart de la publication existante.
async function published(name) {
  const res = await fetch(`${RELEASE}/${name}`);
  if (!res.ok) throw new Error(`${name} introuvable dans la publication (${res.status})`);
  return res.json();
}
const before = MODE === 'all' ? null : await published('manifest.json');
const indexBefore = MODE === 'all' ? null : await published('index.json');
const only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
const manifest = { v: 1, version: VERSION, generated: new Date().toISOString(), cities: [] };
// Index léger : l'emprise de chaque commune (mètres, Lambert-93), pour savoir quels fichiers
// charger pour un tracé donné.
const index = { v: 1, version: VERSION, cities: [] };
const errors = [];

for (const [code, name, nbSegments, totalMm, nbBlocks] of list) {
  if (only && !only.has(code)) continue;
  const head = await rpc('city_export_head', { p_code: code });
  const segments = await pages('city_export_segments', code);
  const blocks = await pages('city_export_blocks', code);

  const mm = segments.reduce((sum, s) => sum + s[1], 0);
  const ids = new Set(segments.map((s) => s[0]));
  const problems = [];
  if (!head || head.code !== code) problems.push('en-tête absent');
  if (segments.length !== nbSegments) problems.push(`rues ${segments.length} au lieu de ${nbSegments}`);
  if (ids.size !== segments.length) problems.push('rues en double');
  if (mm !== totalMm) problems.push(`longueur ${mm} au lieu de ${totalMm}`);
  if (blocks.length !== nbBlocks) problems.push(`îlots ${blocks.length} au lieu de ${nbBlocks}`);
  if (segments.some((s) => s[4] === null || s[4].length < 4 || s[4].length % 2 !== 0))
    problems.push('tracé de rue invalide');
  if (segments.some((s) => s[2] >= head.names.length)) problems.push('nom de rue hors liste');
  if (problems.length > 0) {
    errors.push(`${code} ${name} : ${problems.join(', ')}`);
    continue;
  }

  const file = { ...head, segments, blocks };
  const gz = gzipSync(Buffer.from(JSON.stringify(file)), { level: 9 });
  writeFileSync(`${OUT}/${code}.json.gz`, gz);
  manifest.cities.push({
    code,
    name,
    segments: nbSegments,
    total_mm: totalMm,
    blocks: nbBlocks,
    bytes: gz.length,
    sha256: createHash('sha256').update(gz).digest('hex'),
  });
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const s of segments) {
    for (let i = 0; i < s[4].length; i += 2) {
      if (s[4][i] < minX) minX = s[4][i];
      if (s[4][i] > maxX) maxX = s[4][i];
      if (s[4][i + 1] < minY) minY = s[4][i + 1];
      if (s[4][i + 1] > maxY) maxY = s[4][i + 1];
    }
  }
  index.cities.push([
    code,
    [
      head.origin[0] + Math.floor(minX / 1000),
      head.origin[1] + Math.floor(minY / 1000),
      head.origin[0] + Math.ceil(maxX / 1000),
      head.origin[1] + Math.ceil(maxY / 1000),
    ],
  ]);
  console.log(`${code} ${name} : ${nbSegments} rues, ${nbBlocks} îlots, ${gz.length} octets`);
}

if (before) {
  const fresh = new Set(manifest.cities.map((c) => c.code));
  manifest.cities.push(...before.cities.filter((c) => !fresh.has(c.code)));
  index.cities.push(...indexBefore.cities.filter(([code]) => !fresh.has(code)));
}
manifest.cities.sort((a, b) => a.code.localeCompare(b.code));
index.cities.sort((a, b) => a[0].localeCompare(b[0]));
writeFileSync(`${OUT}/manifest.json`, JSON.stringify(manifest));
writeFileSync(`${OUT}/index.json`, JSON.stringify(index));
const total = manifest.cities.reduce((sum, c) => sum + c.bytes, 0);
console.log(`\n${manifest.cities.length} communes publiées, ${(total / 1e6).toFixed(1)} Mo au total`);
if (errors.length > 0) {
  console.error(`\n${errors.length} commune(s) en erreur :\n${errors.join('\n')}`);
  process.exit(1);
}
