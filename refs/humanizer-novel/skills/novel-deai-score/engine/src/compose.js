// 去味指数合成（design D1）：千字密度扣分制
// index = clamp(round(100 - p1 - p2 - p3), 0, 100)
//   p1 = w1 * min(d1*K1, cap_p1)   d1 = 加权命中数/千字
//   p2 = w2 * min(d2*K2, cap_p2)   d2 = 修饰词命中数/千字
//   p3 = w3 * min(max(0, cv_ref-cv)*K3, cap_p3)
// cap_p1=60：保证极端 AI 味文本可低于 spec 锚点 60 分

export function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function composeIndex({ weightedHitSum, charCount, modifierCount, cv, weights }) {
  const kilo = charCount / 1000;
  const d1 = kilo > 0 ? weightedHitSum / kilo : 0;
  const d2 = kilo > 0 ? modifierCount / kilo : 0;
  const caps = weights.penalty_caps;

  const p1 = weights.w1 * Math.min(d1 * weights.K1, caps.p1);
  const p2 = weights.w2 * Math.min(d2 * weights.K2, caps.p2);
  const p3 = weights.w3 * Math.min(Math.max(0, weights.cv_ref - cv) * weights.K3, caps.p3);

  const index = clamp(Math.round(100 - p1 - p2 - p3), 0, 100);
  return { index, parts: { d1, d2, cv, p1, p2, p3 } };
}
