// Range les rues d'une région en carrés (tuiles z14) compacts. Appelé depuis fabriquer.py.
// Découpage : une rue normale est coupée aux carrefours entre rues normales, une voie bonus à tous
// les carrefours, et chaque rue au passage d'une région z7 à l'autre (même découpage quelle que
// soit la région qui la lit). Un morceau est désigné par : voie OSM × 2048 + rang de son premier point.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <unordered_map>
#include <vector>
#include <zlib.h>
using namespace std;
typedef uint8_t u8; typedef int64_t i64; typedef uint64_t u64;
static void vi(string& s, u64 v) { while (v > 127) { s += char(v & 127 | 128); v >>= 7; } s += char(v); }
static void zz(string& s, i64 v) { vi(s, (u64(v) << 1) ^ u64(v >> 63)); }
static int tx(double lon, int z) { int n = 1 << z; int t = floor((lon + 180) / 360 * n); return max(0, min(n - 1, t)); }
static int ty(double lat, int z) {
  double r = max(-85.05112, min(85.05112, lat)) * M_PI / 180; int n = 1 << z;
  int t = floor((1 - asinh(tan(r)) / M_PI) / 2 * n); return max(0, min(n - 1, t));
}
static string pack(const string& in) {
  z_stream z{}; deflateInit2(&z, 9, Z_DEFLATED, 31, 9, Z_DEFAULT_STRATEGY);
  string out(deflateBound(&z, in.size()) + 32, 0);
  z.next_in = (Bytef*)in.data(); z.avail_in = in.size(); z.next_out = (Bytef*)&out[0]; z.avail_out = out.size();
  deflate(&z, Z_FINISH); out.resize(z.total_out); deflateEnd(&z); return out;
}
struct Run { i64 way; u8 flags; int name; int start; vector<int> pts; int from; };
// xy : lon, lat en 1e-7 degré. Écrit dans `path` les carrés de la région z7 (cx, cy) ; renvoie leur nombre.
// Format d'écriture : pour chaque carré, x u32, y u32, taille u32, octets gzip. stats : morceaux, m normaux, m bonus.
extern "C" i64 build(i64 n, const i64* id, const u8* cls, const int* name, const i64* off, const int* xy,
                     const char* names, const i64* noff, int cx, int cy, const char* path, double* stats) {
  i64 m = off[n];
  unordered_map<u64, u8> cnt; cnt.reserve(m * 1.3);  // bits 0-1 : rues normales ; bits 2-3 : toutes
  auto key = [&](i64 i) { return (u64(uint32_t(xy[2 * i])) << 32) | uint32_t(xy[2 * i + 1]); };
  for (i64 w = 0; w < n; w++) for (i64 i = off[w]; i < off[w + 1]; i++) {
    u8& c = cnt[key(i)]; int a = c & 3, b = c >> 2;
    if (cls[w] != 15 && a < 2) a++;
    if (b < 2) b++;
    c = a | b << 2;
  }
  struct Tile { vector<Run> runs; };
  unordered_map<u64, Tile> tiles;
  double pieces = 0, normal = 0, bonus = 0;
  vector<u8> cut; vector<int> c7;
  for (i64 w = 0; w < n; w++) {
    i64 o = off[w]; int k = off[w + 1] - o;
    if (k < 2 || k > 2047) continue;
    cut.assign(k, 0); c7.resize(k);
    for (int i = 0; i < k; i++) {
      c7[i] = tx(xy[2 * (o + i)] / 1e7, 7) * 128 + ty(xy[2 * (o + i) + 1] / 1e7, 7);
      u8 c = cnt[key(o + i)];
      if (i && i < k - 1 && ((cls[w] == 15 ? c >> 2 : c & 3) >= 2 || c7[i] != c7[i - 1])) cut[i] = 1;
    }
    for (int s = 0; s < k - 1;) {
      int e = s + 1; while (e < k - 1 && !cut[e]) e++;
      double len = 0;
      vector<u64> hit;
      for (int i = s; i < e; i++) {
        double x1 = xy[2 * (o + i)] / 1e7, y1 = xy[2 * (o + i) + 1] / 1e7, x2 = xy[2 * (o + i) + 2] / 1e7, y2 = xy[2 * (o + i) + 3] / 1e7;
        double la = (y1 + y2) / 2 * M_PI / 180, q = 1 - 0.00669437999014 * sin(la) * sin(la);
        double kx = 6378137 / sqrt(q) * cos(la) * M_PI / 180, ky = 6378137 * (1 - 0.00669437999014) / (q * sqrt(q)) * M_PI / 180;
        len += hypot((x2 - x1) * kx, (y2 - y1) * ky);
        int ax = tx(min(x1, x2), 14), bx = tx(max(x1, x2), 14), ay = ty(max(y1, y2), 14), by = ty(min(y1, y2), 14);
        ax = max(ax, cx << 7); bx = min(bx, (cx << 7) + 127); ay = max(ay, cy << 7); by = min(by, (cy << 7) + 127);
        for (int x = ax; x <= bx; x++) for (int y = ay; y <= by; y++) {
          u64 t = u64(x) << 32 | uint32_t(y);
          if (find(hit.begin(), hit.end(), t) == hit.end()) hit.push_back(t);
        }
      }
      if (len >= 1) {
        // Compté une seule fois dans le monde : par la région de son premier point.
        if (c7[s] == cx * 128 + cy) { pieces++; (cls[w] == 15 ? bonus : normal) += len; }
        for (u64 t : hit) {
          auto& runs = tiles[t].runs;
          if (!runs.empty() && runs.back().way == id[w] && runs.back().from == s) { runs.back().pts.push_back(e); runs.back().from = e; }
          else runs.push_back({id[w], cls[w], name[w], s, {s, e}, e});
          runs.back().name = name[w];
        }
      }
      s = e;
    }
  }
  unordered_map<i64, i64> at; at.reserve(n * 1.3);
  for (i64 w = 0; w < n; w++) at[id[w]] = off[w];
  FILE* f = fopen(path, "ab"); if (!f) return -1;
  vector<u64> order; for (auto& t : tiles) order.push_back(t.first);
  sort(order.begin(), order.end());
  for (u64 t : order) {
    auto& runs = tiles[t].runs;
    sort(runs.begin(), runs.end(), [](const Run& a, const Run& b) { return a.way != b.way ? a.way < b.way : a.start < b.start; });
    uint32_t X = t >> 32, Y = uint32_t(t);
    map<int, int> local; string head, body; int nn = 0;
    for (auto& r : runs) if (r.name >= 0 && !local.count(r.name)) {
      local[r.name] = nn++; i64 a = noff[r.name], b = noff[r.name + 1]; vi(head, b - a); head.append(names + a, b - a);
    }
    i64 pw = 0; double N = 1 << 14;
    i64 px = llround((X / N * 360 - 180) * 1e6), py = llround(atan(sinh(M_PI * (1 - 2 * Y / N))) * 180 / M_PI * 1e6);
    vi(body, runs.size());
    for (auto& r : runs) {
      zz(body, r.way - pw); pw = r.way; vi(body, r.flags); vi(body, r.name < 0 ? 0 : local[r.name] + 1);
      int last = r.pts.back(); i64 o = at[r.way];
      vi(body, r.start); vi(body, last - r.start + 1);
      for (int i = r.start; i <= last; i++) {
        i64 x = llround(xy[2 * (o + i)] / 10.0), y = llround(xy[2 * (o + i) + 1] / 10.0);
        zz(body, x - px); zz(body, y - py); px = x; py = y;
      }
      vi(body, r.pts.size() - 2);
      for (size_t i = 1; i + 1 < r.pts.size(); i++) vi(body, r.pts[i] - r.pts[i - 1]);
    }
    string raw; vi(raw, nn); raw += head; raw += body;
    string z = pack(raw); uint32_t h[3] = {X, Y, uint32_t(z.size())};
    fwrite(h, 4, 3, f); fwrite(z.data(), 1, z.size(), f);
  }
  fclose(f);
  stats[0] += pieces; stats[1] += normal; stats[2] += bonus;
  return order.size();
}
