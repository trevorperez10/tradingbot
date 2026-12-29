/* Resting bids on both players: net.simulate(strict=True) in C, with the wanted price given as an array.
   e: n events (arrival time, raw0, raw1): raw = price before leaning and rounding down, NaN = no quote.
   b: nb books (ts, open, bid p x5, bid q x5, ask p x5, ask q x5), player 0's book. t: nt trades (ts, price, qty, taker bought player 0).
   out: rows (ts, player, price, contracts). Returns the number of fills; sent[0] = requests. */
#include <math.h>
#define EPS 1e-9
static double queue(const double *b, int j, double p) {
  int n = 0; double last = 0;
  for (int i = 0; i < 5; i++) {
    double q = j == 0 ? b[2 + i] : 1 - b[12 + i], s = j == 0 ? b[7 + i] : b[17 + i];
    if (isnan(q)) break;
    if (fabs(q - p) < 1e-6) return s;
    n++; last = q;
  }
  return n && p < last - 1e-6 ? INFINITY : 0;
}
int run(const double *e, int n, const double *b, int nb, const double *t, int nt, double band, double skew, double net, double size, int through, double *out, int cap, long *sent) {
  double q[2] = {NAN, NAN}, left[2] = {0, 0}, held[2] = {0, 0}, ahead[2] = {0, 0};
  int i = 0, k = 0, m = 0, f = 0;
  while (i < n || k < nt) {
    if (i < n && (k >= nt || e[3 * i] <= t[4 * k])) {
      const double *r = e + 3 * i++;
      while (m < nb && b[22 * m] <= r[0]) m++;
      const double *B = m ? b + 22 * (m - 1) : 0;
      for (int j = 0; j < 2; j++) {
        double lead = held[j] - held[1 - j], room = net - lead, x = r[1 + j];
        if (!isnan(x)) x = floor((x - skew * (lead > 0 ? lead : 0) / net) * 100 + 1e-6) / 100;
        double ask = B ? (j == 0 ? B[12] : 1 - B[2]) : NAN;
        if (isnan(x) || x < 0.02 || room <= 1e-6 || !B || B[1] != 1 || isnan(ask) || x >= ask - 1e-6) { if (!isnan(q[j])) (*sent)++; q[j] = NAN; continue; }
        if (isnan(q[j]) || fabs(x - q[j]) > band + 1e-6 || left[j] <= 1e-6) { (*sent)++; q[j] = x; ahead[j] = queue(B, j, x); left[j] = size < room ? size : room; }
      }
    } else {
      const double *r = t + 4 * k++;
      int j = r[3] > 0.5 ? 1 : 0;                       /* the taker bought player 0: hits bids for player 1 */
      double p = j == 0 ? r[1] : 1 - r[1], got = 0, room = net - (held[j] - held[1 - j]);
      if (isnan(q[j]) || left[j] <= 1e-6 || p > q[j] + 1e-6) continue;
      if (p < q[j] - 1e-6) got = r[2];
      else { ahead[j] -= r[2]; if (ahead[j] < 0 && !through) got = -ahead[j]; if (ahead[j] < 0) ahead[j] = 0; }
      if (got > left[j]) got = left[j];
      if (got > room) got = room;
      if (got > 1e-6 && f < cap) { left[j] -= got; held[j] += got; double *o = out + 4 * f++; o[0] = r[0]; o[1] = j; o[2] = q[j]; o[3] = got; }
    }
  }
  return f;
}
