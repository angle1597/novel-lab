// score + LLM 结构评审编排（异步入口；确定性基线不变）
// 短文本：仅级2全局评审；长文本：级1抽样分块评审（确定性等距抽样，最多4块）→ 级2综合
// 罚分：级2已验证维度的均分 s（0-10），s ≥ gate 不罚，否则罚 w*(gate-s)，封顶 cap_llm
import { clamp } from './compose.js';
import {
  buildChunkJudgeMessages,
  buildGlobalJudgeMessages,
  structureJudgeWithDegrade,
  promptVersion,
} from './llm/structure.js';

const JUDGE_MAX_CHUNKS = 4;
const LT_DEFAULTS = { llm_gate: 8, w_llm: 5, cap_llm: 15 };

// 确定性等距抽样：均匀覆盖全文，无随机源
export function sampleChunks(chunks, maxCount = JUDGE_MAX_CHUNKS) {
  if (chunks.length <= maxCount) return chunks;
  const stride = chunks.length / maxCount;
  return Array.from({ length: maxCount }, (_, i) => chunks[Math.floor(i * stride)]);
}

function llmPenalty(avgScore, lt) {
  if (avgScore === null || avgScore >= lt.llm_gate) return 0;
  return clamp(lt.w_llm * (lt.llm_gate - avgScore), 0, lt.cap_llm);
}

export async function scoreTextWithJudge(text, opts = {}) {
  const base = opts.scoreTextFn(text, opts); // scoreText（含长文本分块路径）
  if (base.error) return base;

  const provider = opts.provider ?? null;
  const promptPath = opts.structurePromptPath;
  if (!provider || !promptPath) {
    return { ...base, llm_judge: { enabled: false, skipped: true, reason: provider ? 'missing_prompt' : 'missing_provider' } };
  }

  const weightsRaw = opts.weightsRaw ? JSON.parse(opts.weightsRaw) : {};
  const lt = { ...LT_DEFAULTS, ...(weightsRaw.longtext || {}) };

  const isLong = Boolean(base.longtext);
  let chunkSummaries = [];
  let chunkDetails = [];
  let globalSource = null;
  let degraded = false;
  let degradeError = null;

  if (isLong) {
    // 级1：抽样分块评审（证据对块文本校验）
    const sampled = sampleChunks(base.longtext.chunks);
    for (const c of sampled) {
      const chunkText = text.slice(c.start, c.end);
      const r = await structureJudgeWithDegrade({
        provider,
        messages: buildChunkJudgeMessages({ chunkText, promptPath }),
        temperature: opts.judgeTemperature ?? 0,
        sourceText: chunkText,
      });
      if (r.degraded) {
        degraded = true;
        degradeError = r.error ?? 'chunk_judge_degraded';
        continue;
      }
      chunkSummaries.push({ seq: c.seq, index: c.index, ...r.judge });
      chunkDetails.push({ seq: c.seq, dimensions: r.judge.dimensions, rejected: r.judge.rejected });
    }
  } else {
    globalSource = text;
  }

  // 级2：全局综合（短文本直接读全文；长文本读分块摘要 + 确定性统计）
  const stats = isLong
    ? {
        index_surface: base.index,
        chunk_index_mean: base.longtext.chunk_index_mean,
        chunk_index_cv: base.longtext.chunk_index_cv,
        motif_max_count: base.longtext.motif_repetition.max_count,
        section_isomorphism: base.longtext.section_isomorphism,
      }
    : { index_surface: base.index, char_count: base.char_count };
  const g = await structureJudgeWithDegrade({
    provider,
    messages: buildGlobalJudgeMessages({ text: globalSource, chunkSummaries, stats, promptPath }),
    temperature: opts.judgeTemperature ?? 0,
    sourceText: globalSource,
  });
  if (g.degraded) {
    degraded = true;
    degradeError = degradeError ?? g.error ?? 'global_judge_degraded';
  }

  // 罚分：只取已验证维度；无任何已验证维度时不罚（保守）
  let avgScore = null;
  const dims = g.judge ? g.judge.dimensions : [];
  if (dims.length > 0) {
    avgScore = dims.reduce((a, d) => a + d.score, 0) / dims.length;
  }
  const penalty = g.judge ? llmPenalty(avgScore, lt) : 0;
  const detPenalty = isLong ? base.longtext.structure.total : 0;
  const indexOverall = clamp(Math.round(base.index - detPenalty - penalty), 0, 100);

  const out = {
    ...base,
    index_overall: indexOverall,
    llm_judge: {
      enabled: true,
      degraded,
      ...(degradeError ? { error: degradeError } : {}),
      model: opts.modelId ?? null,
      prompt_version: promptVersion(promptPath),
      temperature: opts.judgeTemperature ?? 0,
      ...(isLong ? { chunks_judged: chunkDetails.map((c) => c.seq), chunk_details: chunkDetails } : {}),
      ...(g.judge
        ? {
            dimensions: dims,
            rejected_dimensions: g.judge.rejected,
            avg_score: avgScore === null ? null : Number(avgScore.toFixed(2)),
            penalty: Number(penalty.toFixed(2)),
            overall_note: g.judge.overall_note,
          }
        : { dimensions: [], penalty: 0 }),
      gates: { llm_gate: lt.llm_gate, cap_llm: lt.cap_llm },
      note: '罚分仅计入 evidence_verified=true 的维度；结构层为概率判断，与确定性规则层分列',
    },
  };
  return out;
}
