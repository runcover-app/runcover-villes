// Trame des rues : pour chaque carré z14, les 16 x 16 petites cases (z18, 150 m au plus) où passe une
// rue normale. 32 octets par carré. Sert à dessiner la vraie forme des villes sans limite officielle.
#include <cstdint>
#include <cmath>
#include <vector>
#include <zlib.h>
extern "C" int64_t trame(const uint8_t* idx, int64_t n, const uint8_t* data, uint8_t* out) {
  std::vector<uint8_t> b;
  const double Z = 262144;
  for (int64_t i = 0; i < n; i++) {
    const uint8_t* e = idx + 12 * i;
    uint32_t tx = e[0] | e[1] << 8, ty = e[2] | e[3] << 8, off, len;
    __builtin_memcpy(&off, e + 4, 4); __builtin_memcpy(&len, e + 8, 4);
    const uint8_t* z = data + off; uint32_t raw; __builtin_memcpy(&raw, z + len - 4, 4);
    b.resize(raw + 16);
    z_stream s{}; s.next_in = (Bytef*)z; s.avail_in = len; s.next_out = b.data(); s.avail_out = raw + 16;
    if (inflateInit2(&s, 31) != Z_OK) return -1;
    int r = inflate(&s, Z_FINISH); inflateEnd(&s); if (r != Z_STREAM_END) return -2;
    const uint8_t* p = b.data();
    auto vi = [&]() { uint64_t v = 0; int k = 0; for (;;) { uint8_t c = *p++; v |= (uint64_t)(c & 127) << k; if (c < 128) return v; k += 7; } };
    auto zz = [&]() { uint64_t v = vi(); return (int64_t)(v >> 1) ^ -(int64_t)(v & 1); };
    for (uint64_t k = vi(); k; k--) { uint64_t l = vi(); p += l; }
    const double N = 16384;
    int64_t px = llround((tx / N * 360 - 180) * 1e6), py = llround(atan(sinh(M_PI * (1 - 2 * ty / N))) / M_PI * 180 * 1e6);
    uint8_t* o = out + 32 * i;
    auto mark = [&](double x, double y) {
      int64_t a = (int64_t)floor(x) - (int64_t)tx * 16, c = (int64_t)floor(y) - (int64_t)ty * 16;
      if (a >= 0 && a < 16 && c >= 0 && c < 16) o[c * 2 + (a >> 3)] |= 1 << (a & 7);
    };
    for (uint64_t k = vi(); k; k--) {
      zz(); uint64_t kind = vi(); vi(); vi(); uint64_t m = vi();
      double x0 = 0, y0 = 0;
      for (uint64_t j = 0; j < m; j++) {
        px += zz(); py += zz();
        double x = (px / 1e6 + 180) / 360 * Z, y = (1 - asinh(tan(py / 1e6 * M_PI / 180)) / M_PI) / 2 * Z;
        if (kind != 15) {
          if (j) { int st = 1 + (int)(2 * fmax(fabs(x - x0), fabs(y - y0))); if (st < 4000) for (int q = 1; q < st; q++) mark(x0 + (x - x0) * q / st, y0 + (y - y0) * q / st); }
          mark(x, y);
        }
        x0 = x; y0 = y;
      }
      for (uint64_t c = vi(); c; c--) vi();
    }
  }
  return 0;
}
