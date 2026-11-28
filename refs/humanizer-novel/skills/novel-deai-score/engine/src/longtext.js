// 长文本分块评分（> MAX_CHARS 触发）
// 思路：按句边界打包成 ~15000 字的块（不重叠，避免命中跨块重复计数），
// 每块独立跑短文本管线，再全局聚合；另加三个长文本专属结构特征：
//   1) chunk_index_cv   块间得分均匀度——AI 长文各块得分高度一致（低方差）
//   2) motif_repetition 数字/中文数字母题复现——"三千七百户"式数字韵脚
//   3) section_isomorphism 章节同构度——各章长度均匀且收尾句式雷同
// 确定性：全部为文本的纯函数，无随机源；结构罚分上限 cap_structure_total。
import { splitSentences } from './segment.js';
import { charCountOf, loadScoringAssets, scoreWithLoaded, mergeDefaults } from './core.js';
import { composeIndex } from './compose.js';

const CHUNK_CHARS = 15000;   // 单块目标字数（去空白）
const MIN_CHUNK_CHARS = 6000; // 末块小于此值时并入前块

const LT_DEFAULTS = {
  uniformity_gate_index: 80,  // 块均分低于此值时才启用均匀度罚分（干净文本均匀是正常的）
  uniformity_cv_ref: 0.15,
  w_uniformity: 4,
  K_uniformity: 10,
  cap_uniformity: 8,
  motif_min_count: 4,
  w_motif: 2,
  cap_motif: 10,
  iso_modal_frac: 0.6,        // 收尾句式众数占比阈值
  iso_modal_frac_high: 0.9,
  w_iso: 3,
  w_iso_high: 5,
  cap_isomorphism: 8,
  cap_structure_total: 20,
};

const MOTIF_RE = /[0-9０-９零一二两三四五六七八九十百千万亿]{2,}/g;
const SECTION_MARK_RE = /^[ \t]*(第[0-9零一二两三四五六七八九十百千万]+[章节回卷][^\n]{0,30}|[—－]{2,}|-{3,}|\*{3,}|={3,})[ \t]*$/gm;

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function stdevCv(values) {
  if (!values || values.length < 2) return 0;
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  if (mean === 0) return 0;
  const variance = values.reduce((acc, v) => acc + (v - mean) ** 2, 0) / values.length;
  return Math.sqrt(variance) / mean;
}

// 按句边界打包： sentences 来自全文分句（含绝对偏移），
// 累积字数达到 CHUNK_CHARS 即成块；单句超长时按字硬切。
export function packChunks(text, sentences, chunkChars = CHUNK_CHARS, minChunkChars = MIN_CHUNK_CHARS) {
  const chunks = [];
  let cur = [];
  let curChars = 0;
  const flush = () => {
    if (cur.length === 0) return;
    chunks.push({
      absStart: cur[0].start,
      absEnd: cur[cur.length - 1].end,
      text: text.slice(cur[0].start, cur[cur.length - 1].end),
      charCount: cur.reduce((a, s) => a + s.length, 0),
    });
    cur = [];
    curChars = 0;
  };
  for (const s of sentences) {
    if (s.length > chunkChars) {
      flush();
      // 单句超长：按去空白字数硬切成若干块
      let segStart = s.start;
      let count = 0;
      let idx = s.start;
      for (; idx < s.end; idx++) {
        if (!/\s/.test(text[idx])) {
          count++;
          if (count === chunkChars) {
            chunks.push({ absStart: segStart, absEnd: idx + 1, text: text.slice(segStart, idx + 1), charCount: count });
            segStart = idx + 1;
            count = 0;
          }
        }
      }
      if (segStart < s.end) {
        chunks.push({ absStart: segStart, absEnd: s.end, text: text.slice(segStart, s.end), charCount: charCountOf(text.slice(segStart, s.end)) });
      }
      continue;
    }
    if (curChars + s.length > chunkChars && cur.length > 0) flush();
    cur.push(s);
    curChars += s.length;
  }
  flush();
  // 末块过小并入前块
  if (chunks.length > 1) {
    const last = chunks[chunks.length - 1];
    if (last.charCount < minChunkChars) {
      const prev = chunks[chunks.length - 2];
      chunks.splice(chunks.length - 2, 2, {
        absStart: prev.absStart,
        absEnd: last.absEnd,
        text: text.slice(prev.absStart, last.absEnd),
        charCount: prev.charCount + last.charCount,
      });
    }
  }
  // 边界连续化（2026-10-11 修复）：句子 span 不含句间分隔符（。，等），
  // 直接按句子 span 切块会在块边界丢标点、且 charCount 少算分隔符导致密度虚高。
  // 修复：块边界连续化（分隔符归入前块），末块延伸到文本尾，charCount 按切片重算。
  chunks[0].absStart = 0;
  for (let i = 0; i < chunks.length - 1; i++) {
    chunks[i].absEnd = chunks[i + 1].absStart;
  }
  chunks[chunks.length - 1].absEnd = text.length;
  for (const c of chunks) {
    c.text = text.slice(c.absStart, c.absEnd);
    c.charCount = charCountOf(c.text);
  }
  return chunks;
}

// 母题复现：数字/中文数字 token 出现次数统计（全文，含对话）
export function motifRepetition(text) {
  const counts = new Map();
  let m;
  MOTIF_RE.lastIndex = 0;
  while ((m = MOTIF_RE.exec(text)) !== null) {
    counts.set(m[0], (counts.get(m[0]) || 0) + 1);
  }
  const top = [...counts.entries()]
    .filter(([, c]) => c >= 2)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 10)
    .map(([token, count]) => ({ token, count }));
  return top;
}

// 章节切分：第X章/节/回 标题行或 ---/*** 分隔行
export function splitSections(text) {
  const marks = [];
  let m;
  SECTION_MARK_RE.lastIndex = 0;
  while ((m = SECTION_MARK_RE.exec(text)) !== null) {
    marks.push(m.index);
  }
  if (marks.length === 0) return [];
  const bounds = [0, ...marks.flatMap((i) => [i, text.length])];
  // marks 交替成为每节结尾与下一节开头（标题行本身归属新节开头段）
  const sections = [];
  let prev = 0;
  for (let i = 0; i < marks.length; i++) {
    sections.push(text.slice(prev, marks[i]));
    prev = marks[i];
  }
  sections.push(text.slice(prev));
  return sections.filter((s) => charCountOf(s) > 0);
}

function endingSignature(section) {
  const ss = splitSentences(section);
  if (ss.length === 0) return 'empty';
  const last = ss[ss.length - 1].text;
  if (last.includes('“') || last.includes('"') || last.endsWith('”')) return 'dialogue';
  if (/[？?]$/.test(last)) return 'question';
  if (/[！!]$/.test(last)) return 'exclaim';
  return 'declare';
}

export function scoreLongText(text, o) {
  const opts = mergeDefaults(o);
  const loaded = loadScoringAssets(opts);
  const lt = { ...LT_DEFAULTS, ...(loaded.weights.longtext || {}) };
  const sourceModel = opts.sourceModel ?? null;

  const sentences = splitSentences(text);
  const chunks = packChunks(text, sentences);

  const chunkResults = chunks.map((c, i) => {
    const r = scoreWithLoaded(c.text, loaded, sourceModel);
    return {
      seq: i + 1,
      start: c.absStart,
      end: c.absEnd,
      char_count: c.charCount,
      index: r.index,
      weighted_hit_count: r.hits.length,
      hits: r.hits.map((h) => ({ ...h, start: h.start + c.absStart, end: h.end + c.absStart, chunk: i + 1 })),
      weightedHitSum: r.weightedHitSum,
      modifierCount: r.modifierCount,
      parts: r.parts,
    };
  });

  // 全局聚合：命中/修饰词/句长变异 全量累计后走同一合成公式
  const totalChars = chunkResults.reduce((a, c) => a + c.char_count, 0);
  const totalHitSum = chunkResults.reduce((a, c) => a + c.weightedHitSum, 0);
  const totalModifiers = chunkResults.reduce((a, c) => a + c.modifierCount, 0);
  const globalCv = stdevCv(sentences.map((s) => s.length));
  const allHits = chunkResults.flatMap((c) => c.hits);
  const { index: indexSurface, parts } = composeIndex({
    weightedHitSum: totalHitSum,
    charCount: totalChars,
    modifierCount: totalModifiers,
    cv: globalCv,
    weights: loaded.weights,
  });

  // 结构特征 1：块间均匀度（仅当块均分偏 低 时，均匀才可疑）
  const chunkIndexes = chunkResults.map((c) => c.index);
  const chunkIndexMean = chunkIndexes.reduce((a, b) => a + b, 0) / chunkIndexes.length;
  const chunkIndexCv = stdevCv(chunkIndexes);
  let pUniformity = 0;
  if (chunkIndexMean < lt.uniformity_gate_index) {
    pUniformity = clamp(
      lt.w_uniformity * Math.max(0, lt.uniformity_cv_ref - chunkIndexCv) * lt.K_uniformity,
      0,
      lt.cap_uniformity,
    );
  }

  // 结构特征 2：母题复现
  const motifTop = motifRepetition(text);
  const motifMaxCount = motifTop.length > 0 ? motifTop[0].count : 0;
  let pMotif = 0;
  if (motifMaxCount >= lt.motif_min_count) {
    pMotif = clamp(lt.w_motif * (motifMaxCount - lt.motif_min_count + 1), 0, lt.cap_motif);
  }

  // 结构特征 3：章节同构度（≥3 节才评估）
  const sections = splitSections(text).filter((s) => charCountOf(s) >= 200);
  let iso = null;
  let pIso = 0;
  if (sections.length >= 3) {
    const sigs = sections.map(endingSignature);
    const sigCounts = {};
    for (const s of sigs) sigCounts[s] = (sigCounts[s] || 0) + 1;
    const modalFrac = Math.max(...Object.values(sigCounts)) / sections.length;
    const lengthCv = stdevCv(sections.map(charCountOf));
    iso = {
      section_count: sections.length,
      section_length_cv: Number(lengthCv.toFixed(4)),
      modal_ending_signature: Object.entries(sigCounts).sort((a, b) => b[1] - a[1])[0][0],
      modal_ending_fraction: Number(modalFrac.toFixed(4)),
    };
    if (lengthCv < 0.15 && modalFrac >= lt.iso_modal_frac) {
      pIso = modalFrac >= lt.iso_modal_frac_high ? lt.w_iso_high : lt.w_iso;
      pIso = Math.min(pIso, lt.cap_isomorphism);
    }
  }

  const structurePenalty = clamp(pUniformity + pMotif + pIso, 0, lt.cap_structure_total);
  const indexOverall = clamp(Math.round(indexSurface - structurePenalty), 0, 100);

  return {
    index: indexSurface,
    index_overall: indexOverall,
    hard_metrics: {
      p_ai_density: parts.d1,
      modifier_density: parts.d2,
      sentence_length_cv: globalCv,
    },
    breakdown: allHits.map((h) => ({
      rule_id: h.rule_id,
      category: h.category,
      sentence_index: h.sentence_index,
      chunk: h.chunk,
      start: h.start,
      end: h.end,
      snippet: h.snippet,
      points: h.weight,
    })),
    longtext: {
      mode: 'chunked',
      chunk_chars: CHUNK_CHARS,
      chunk_count: chunkResults.length,
      chunks: chunkResults.map((c) => ({
        seq: c.seq,
        start: c.start,
        end: c.end,
        char_count: c.char_count,
        index: c.index,
        weighted_hit_count: c.weighted_hit_count,
      })),
      chunk_index_mean: Number(chunkIndexMean.toFixed(2)),
      chunk_index_cv: Number(chunkIndexCv.toFixed(4)),
      motif_repetition: {
        top: motifTop,
        max_count: motifMaxCount,
      },
      section_isomorphism: iso,
      structure: {
        penalties: {
          uniformity: Number(pUniformity.toFixed(2)),
          motif: pMotif,
          isomorphism: pIso,
        },
        total: structurePenalty,
        caps: {
          uniformity: lt.cap_uniformity,
          motif: lt.cap_motif,
          isomorphism: lt.cap_isomorphism,
          total: lt.cap_structure_total,
        },
        notes: [
          'uniformity：块间得分过均匀且均值偏低 → 模板化节奏嫌疑',
          'motif：数字/数字词母题高频复现 → AI 数字韵脚嫌疑',
          'isomorphism：章节长度均匀且收尾句式雷同 → 章节模板嫌疑',
        ],
      },
    },
    modifier_words: loaded.words,
    modifier_count: totalModifiers,
    char_count: totalChars,
    sentence_count: sentences.length,
    weighted_hit_count: allHits.length,
    rules_version: `${loaded.rulesVersion}+${loaded.modelsVersion}+${loaded.wordlistVersion}`,
    weights_version: loaded.weightsVersion,
  };
}
