// Publie le jeu « v2 » (nouveau moteur) : un fichier par ville, un manifest et un index.
// Lit le serveur avec la clé publique de l'app. ONLY=code,code pour ne faire que certaines villes.
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { buildCity } from './city2.mjs';
import { addBlocks } from './blocks2.mjs';
import { buildTiles } from './carres.mjs';

const URL_BASE = process.env.SUPABASE_URL ?? 'https://wwbjvoniqckdnsmzgimd.supabase.co';
const KEY = process.env.SUPABASE_PUBLISHABLE_KEY ?? 'sb_publishable_s9aQTA2YJzVxedVTWZtfnA_HRxrVTu8';
const VERSION = 'v2';
const OUT = 'dist';
const OUT_TILES = 'dist-carres';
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

mkdirSync(OUT, { recursive: true });
mkdirSync(OUT_TILES, { recursive: true });
const only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
const list = await rpc('city2_export_list', {});
const manifest = { v: 2, version: VERSION, generated: new Date().toISOString(), cities: [] };
const index = { v: 2, version: VERSION, cities: [] };
const errors = [];

for (const [code, name, nbSegments] of list) {
  if (only && !only.has(code)) continue;
  const head = await rpc('city2_export_head', { p_code: code });
  const rows = [];
  for (let after = 0; ; ) {
    const page = await rpc('city2_export_segments', { p_code: code, p_after: after, p_limit: PAGE });
    rows.push(...page);
    if (page.length < PAGE) break;
    after = page[page.length - 1][0];
  }
  const problems = [];
  if (!head || head.code !== code) problems.push('en-tête absent');
  if (rows.length !== nbSegments) problems.push(`rues ${rows.length} au lieu de ${nbSegments}`);
  if (new Set(rows.map((r) => r[0])).size !== rows.length) problems.push('rues en double');
  if (rows.some((r) => r[4] === null || r[4].length < 4 || r[4].length % 2 !== 0)) problems.push('tracé invalide');
  if (problems.length > 0) {
    errors.push(`${code} ${name} : ${problems.join(', ')}`);
    continue;
  }
  const { file, stats, bbox } = buildCity(head, rows);
  stats.blocks = addBlocks(file, await rpc('city2_boundary', { p_code: code }));
  const gz = gzipSync(Buffer.from(JSON.stringify(file)), { level: 9 });
  writeFileSync(`${OUT}/${code}.json.gz`, gz);
  writeFileSync(`${OUT_TILES}/${code}.carres`, buildTiles(file));
  manifest.cities.push({ code, name, ...stats, bytes: gz.length, sha256: createHash('sha256').update(gz).digest('hex') });
  index.cities.push([code, bbox]);
  console.log(`${code} ${name} : ${stats.segments} rues, ${(stats.total_mm / 1e6).toFixed(1)} km + bonus ${(stats.bonus_mm / 1e6).toFixed(1)} km, ${gz.length} octets`);
}

// Les villes déjà publiées et non refaites cette fois restent dans la publication.
const RELEASE = `https://github.com/${process.env.GITHUB_REPOSITORY ?? 'runcover-app/runcover-villes'}/releases/download/${VERSION}`;
async function published(name) {
  const res = await fetch(`${RELEASE}/${name}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${name} illisible dans la publication (${res.status})`);
  return res.json();
}
const before = await published('manifest.json');
const indexBefore = await published('index.json');
if (before && indexBefore) {
  const fresh = new Set(manifest.cities.map((c) => c.code));
  manifest.cities.push(...before.cities.filter((c) => !fresh.has(c.code)));
  index.cities.push(...indexBefore.cities.filter(([code]) => !fresh.has(code)));
}
manifest.cities.sort((a, b) => a.code.localeCompare(b.code));
index.cities.sort((a, b) => a[0].localeCompare(b[0]));
writeFileSync(`${OUT}/manifest.json`, JSON.stringify(manifest));
writeFileSync(`${OUT}/index.json`, JSON.stringify(index));
console.log(`\n${manifest.cities.length} villes publiées, ${(manifest.cities.reduce((s, c) => s + c.bytes, 0) / 1e6).toFixed(1)} Mo`);
if (errors.length > 0) {
  console.error(`\n${errors.length} ville(s) en erreur :\n${errors.join('\n')}`);
  process.exit(1);
}
