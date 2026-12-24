// Longueur des rues normales (sans bonus) de chaque carré z14 d'un bloc, en mètres.
#include <cstdint>
#include <cmath>
#include <vector>
#include <zlib.h>
static const double RAD = M_PI / 180, E2 = 0.00669437999014;
extern "C" int64_t sommes(const uint8_t* idx, int64_t n, const uint8_t* data, double* out) {
  std::vector<uint8_t> b; std::vector<double> X, Y; std::vector<int64_t> cut;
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
    double N = 16384;
    int64_t px = llround((tx / N * 360 - 180) * 1e6), py = llround(atan(sinh(M_PI * (1 - 2 * ty / N))) / RAD * 1e6);
    double sum = 0;
    for (uint64_t k = vi(); k; k--) {
      zz(); uint64_t kind = vi(); vi(); vi(); uint64_t m = vi();
      X.resize(m); Y.resize(m);
      for (uint64_t j = 0; j < m; j++) { px += zz(); py += zz(); X[j] = px / 1e6; Y[j] = py / 1e6; }
      cut.assign(1, 0); int64_t at = 0;
      for (uint64_t c = vi(); c; c--) { at += vi(); cut.push_back(at); }
      cut.push_back((int64_t)m - 1);
      if (kind == 15) continue;
      for (size_t c = 1; c < cut.size(); c++) {
        int64_t a = cut[c - 1];
        double r = Y[a] * RAD;
        if ((uint32_t)floor((X[a] + 180) / 360 * N) != tx || (uint32_t)floor((1 - asinh(tan(r)) / M_PI) / 2 * N) != ty) continue;
        for (int64_t j = a + 1; j <= cut[c]; j++) {
          double la = (Y[j] + Y[j - 1]) / 2 * RAD, w = 1 - E2 * sin(la) * sin(la);
          double kx = 6378137 / sqrt(w) * cos(la) * RAD, ky = 6378137 * (1 - E2) / (w * sqrt(w)) * RAD;
          sum += hypot((X[j] - X[j - 1]) * kx, (Y[j] - Y[j - 1]) * ky);
        }
      }
    }
    out[i] = sum;
  }
  return 0;
}
