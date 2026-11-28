// score 入口（tasks 3.6 + 长文本分块）：scoreText(text, opts) → 结构化结果或结构化错误
// ≤ MAX_CHARS 走原短文本路径（输出结构不变）；> MAX_CHARS 委托 longtext 滑窗分块路径
import { MAX_CHARS, mergeDefaults, charCountOf, loadScoringAssets, scoreWithLoaded } from './core.js';
import { scoreLongText } from './longtext.js';

export { MAX_CHARS };

export function scoreText(text, opts = {}) {
  const o = mergeDefaults(opts);
  if (typeof text !== 'string' || text.trim().length === 0) {
    return { error: { code: 'EMPTY_TEXT', message: '文本为空' } };
  }
  const chars = charCountOf(text);
  if (chars > MAX_CHARS) {
    return scoreLongText(text, o);
  }

  const loaded = loadScoringAssets(o);
  const r = scoreWithLoaded(text, loaded, o.sourceModel ?? null);
  const { hits, parts } = r;

  return {
    index: r.index,
    hard_metrics: {
      p_ai_density: parts.d1,
      modifier_density: parts.d2,
      sentence_length_cv: parts.cv,
    },
    breakdown: hits.map((h) => ({
      rule_id: h.rule_id,
      category: h.category,
      sentence_index: h.sentence_index,
      start: h.start,
      end: h.end,
      snippet: h.snippet,
      points: h.weight,
    })),
    modifier_words: loaded.words,
    modifier_count: r.modifierCount,
    char_count: r.chars,
    sentence_count: r.sentenceCount,
    weighted_hit_count: hits.length,
    rules_version: `${loaded.rulesVersion}+${loaded.modelsVersion}+${loaded.wordlistVersion}`,
    weights_version: loaded.weightsVersion,
  };
}
