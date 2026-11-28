// polish 管线（tasks 6.2-6.5，design D5/D8/D9）
// extract → 硬过滤 → rewrite → score+judge → 质量门循环（定点重写/提前停/上限停）→ 回滚 → diff
import fs from 'node:fs';
import path from 'node:path';
import yaml from './vendor/js-yaml.mjs';
import { loadRules, loadModelProfiles, matchRules } from './rules.js';
import { splitSentences } from './segment.js';
import { findDialogueSpans } from './dialogue.js';
import { scoreText, MAX_CHARS } from './score.js';
import { charCountOf } from './core.js';
import { packChunks } from './longtext.js';
import { applyHardFilter } from '../hard-filter.js';
import { createProvider } from './llm/adapter.js';
import { buildRewriteSystemPrompt, loadRewriteAssets } from './llm/prompts.js';
import { judgeWithDegrade } from './llm/judge.js';
import { extractEntitiesWithDegrade } from './llm/extract.js';
import { buildDiff } from './diff.js';

const DEFAULT_ROOT = process.cwd();

function loadProfile(qualityProfile, profilesDir) {
  if (typeof qualityProfile === 'object') return qualityProfile;
  const p = path.join(profilesDir, `${qualityProfile}.yaml`);
  const doc = yaml.load(fs.readFileSync(p, 'utf8'));
  if (!doc || typeof doc.threshold !== 'number') {
    throw new Error(`quality_profile 加载失败: ${p}`);
  }
  return { id: doc.id ?? qualityProfile, threshold: doc.threshold, max_rewrites: doc.max_rewrites, min_gain: doc.min_gain };
}

function defaultScoreFn(root) {
  return (t) =>
    scoreText(t, {
      rulesDir: path.join(root, 'rules/patterns'),
      modelsDir: path.join(root, 'rules/models'),
      wordlistPath: path.join(root, 'rules/wordlists/modifiers.yaml'),
      weightsPath: path.join(root, 'engine/config/weights.json'),
      sourceModel: null,
    });
}

// 长文本润色（polish 跟进 score 分块能力，2026-10-11）：
// packChunks 分块 → 逐块走短文本管线（复用全部质量门/护栏）→ 块间分隔原样保留拼接
// 干净块（指数 ≥ 阈值）直接保留，不耗 LLM 调用；单块回滚不影响其他块
async function polishLongText(opts) {
  const { text, profile: qualityProfile = 'basic', root = DEFAULT_ROOT } = opts;
  const profile = loadProfile(qualityProfile, path.join(root, 'rules/profiles'));
  const realScore = opts.scoreFn ?? defaultScoreFn(root);
  const chunks = packChunks(text, splitSentences(text));
  const scoreBefore = realScore(text);

  let joined = '';
  let prevEnd = 0;
  let iterations = 0;
  let rolledBack = false;
  let anyChunkPolished = false;
  const degraded = { judge: false, extract: false };
  const chunkSummaries = [];
  const hardFilterRemovals = [];

  for (const c of chunks) {
    joined += text.slice(prevEnd, c.absStart); // 块间分隔符/空白原样保留
    prevEnd = c.absEnd;
    const chunkText = text.slice(c.absStart, c.absEnd);

    // 预评分：干净块直接保留（"没病不改"，且省 LLM 调用）
    const pre = realScore(chunkText);
    if (pre.index >= profile.threshold) {
      joined += chunkText;
      chunkSummaries.push({ chars: c.charCount, action: 'skipped_clean', index: pre.index });
      continue;
    }

    let r;
    if (charCountOf(chunkText) > MAX_CHARS) {
      // 防御分支：分块已保证 ≤15000，理论不可达；万一超限按长文本再分（深度有限，必然终止）
      const r2 = await polishLongText({ ...opts, text: chunkText });
      r = { polished_text: r2.polished_text, score: r2.score, iterations: r2.iterations, rolled_back: r2.rolled_back, degraded: r2.degraded, hard_filter_removals: r2.hard_filter_removals };
    } else {
      r = await polishText({ ...opts, text: chunkText });
    }
    if (r.error) throw new Error(`分块润色失败: ${r.error.code}`);
    iterations += r.iterations;
    rolledBack = rolledBack || r.rolled_back;
    if (r.degraded?.judge) degraded.judge = true;
    if (r.degraded?.extract) degraded.extract = true;
    hardFilterRemovals.push(...(r.hard_filter_removals || []));
    joined += r.polished_text;
    anyChunkPolished = true;
    chunkSummaries.push({
      chars: c.charCount,
      action: r.rolled_back ? 'rolled_back' : 'polished',
      before: r.score.before,
      after: r.score.after,
    });
  }
  joined += text.slice(prevEnd);

  const scoreAfter = realScore(joined);
  return {
    polished_text: joined,
    diff: [], // 长文本 Diff 由调用方按需对全文生成（句子级 LCS 在 2 万字量级成本可控，但默认省略以减小响应体积）
    score: { before: scoreBefore.index, after: scoreAfter.index },
    iterations,
    profile: profile.id,
    rolled_back: rolledBack,
    hard_filter_removals: hardFilterRemovals,
    degraded,
    any_chunk_polished: anyChunkPolished,
    longtext: { mode: 'chunked_polish', chunk_count: chunks.length, chunks: chunkSummaries },
  };
}

export async function polishText(opts = {}) {
  const {
    text,
    sourceModel = null,
    genre = null,
    toggles = { preach: true, quant: true, split: false },
    qualityProfile = 'basic',
    provider = null,
    llmConfig = null,
    scoreFn = null,
    lengthGuard = true,
    rewriteTemperature = 0.7,
    judgeTemperature = 0,
    maxChars = 20000,
    root = DEFAULT_ROOT,
    judgePromptPath,
    extractPromptPath,
  } = opts;
  if (typeof text !== 'string' || text.trim().length === 0) {
    return { error: { code: 'EMPTY_TEXT', message: '文本为空' } };
  }
  // 长文本：>20000 字自动分块润色（2026-10-11 polish 跟进 score 的分块能力）
  if (charCountOf(text) > MAX_CHARS) {
    return polishLongText(opts);
  }
  const profile = loadProfile(qualityProfile, path.join(root, 'rules/profiles'));
  const prov = provider ?? createProvider(llmConfig);
  const judgePath = judgePromptPath ?? path.join(root, 'prompts', 'judge.md');
  const extractPath = extractPromptPath ?? path.join(root, 'prompts', 'extract.md');

  const { rules } = loadRules(path.join(root, 'rules/patterns'));
  const { profiles: modelProfiles } = loadModelProfiles(path.join(root, 'rules/models'));
  const weights = JSON.parse(fs.readFileSync(path.join(root, 'engine/config/weights.json'), 'utf8'));
  const { strategyText, genreStyle } = loadRewriteAssets({ sourceModel, genre, root });
  const realScore = scoreFn ?? defaultScoreFn(root);

  const match = (candidate) =>
    matchRules({
      text: candidate,
      rules,
      sentences: splitSentences(candidate),
      dialogueSpans: findDialogueSpans(candidate),
      sourceModel,
      modelProfiles,
      weights,
    });

  const degraded = { judge: false, extract: false };
  const scoreBefore = realScore(text);

  // 1. 实体保护词表
  const ent = await extractEntitiesWithDegrade({ provider: prov, text, extractPromptPath: extractPath, temperature: judgeTemperature });
  degraded.extract = ent.degraded === true;
  const protection = ent.entities;

  // 2. 硬过滤
  const hf = applyHardFilter({ text, rules, dialogueSpans: findDialogueSpans(text) });
  const intermediate = hf.text;
  const hardFilterRemovals = hf.removals;

  // rewrite 调用（targetLines 为空 = 全篇改写；否则定点改写指定行）
  async function rewriteCall(candidate, targetLines = null) {
    const hits = match(candidate);
    const filteredHits = targetLines
      ? hits.filter((h) => targetLines.some((l) => h.start >= l.start && h.start < l.end))
      : hits;
    const system = buildRewriteSystemPrompt({ strategyText, genreStyle, hits: filteredHits, rules, toggles });
    const userContent = targetLines
      ? `只改写以下段落（按原顺序输出改写结果，除改写结果外不要输出任何内容）：\n\n${targetLines.map((l) => l.text).join('\n\n')}`
      : candidate;
    const { content } = await prov.chat({
      messages: [
        { role: 'system', content: system },
        { role: 'user', content: userContent },
      ],
      temperature: rewriteTemperature,
    });
    return content.trim();
  }

  // 一轮候选的验收：字数守恒 → 实体保护 → judge 忠实性
  // 字数守恒 ±20%（短文本容差调整曾试验后回退：绝对余量会让超短文本失去内容保护，见 2026-09-30 校准记录）
  function lengthOk(candidateText) {
    if (!lengthGuard) return true;
    const la = text.replace(/\s/g, '').length;
    const lb = candidateText.replace(/\s/g, '').length;
    if (la === 0) return true;
    return Math.abs(lb - la) / la <= 0.2;
  }

  async function accept(candidateText) {
    if (!lengthOk(candidateText)) {
      return { ok: false, fail: 'length' };
    }
    const missing = protection.filter((e) => !candidateText.includes(e));
    if (missing.length > 0) return { ok: false, fail: 'entities', missing };
    const j = await judgeWithDegrade({ provider: prov, original: text, rewritten: candidateText, judgePromptPath: judgePath, judgeTemperature });
    if (j.degraded) degraded.judge = true;
    if (j.judge && (!j.judge.fidelity_ok || j.judge.entities_renamed.length > 0)) {
      return { ok: false, fail: 'fidelity', judge: j.judge };
    }
    const sc = realScore(candidateText);
    return { ok: true, score: sc, judge: j.judge };
  }

  let best = { text, index: scoreBefore.index };
  let iterations = 0;
  let rolledBack = false;
  let rollbackReason = null;
  let lastJudge = null;

  // 3. 第一轮：全篇软改写
  const r0 = await rewriteCall(intermediate);
  const a0 = await accept(r0);
  if (!a0.ok) {
    rolledBack = true;
    const scoreAfter = realScore(best.text);
    return {
      polished_text: best.text,
      diff: buildDiff(text, best.text, match(text)),
      score: { before: scoreBefore.index, after: scoreAfter.index },
      iterations,
      profile: profile.id,
      rolled_back: rolledBack,
      rollback_reason: a0.fail,
      hard_filter_removals: hardFilterRemovals,
      degraded,
    };
  }
  if (a0.score.index > best.index) best = { text: r0, index: a0.score.index };
  lastJudge = a0.judge;

  // 4. 质量门循环：定点重写低分段落
  let curText = r0;
  let curIndex = a0.score.index;
  while (curIndex < profile.threshold && iterations < profile.max_rewrites) {
    if (!lastJudge || degraded.judge) break; // 降级路径：跳过定点重写
    const lines = curText.split('\n');
    const lowIdx = [];
    for (const p of lastJudge.paragraphs) {
      if (p.score < profile.threshold && Number.isInteger(p.index) && p.index >= 0 && p.index < lines.length) {
        lowIdx.push(p.index);
      }
    }
    if (lowIdx.length === 0) {
      // 兜底（9.2 校准）：judge 认为无低分段，但规则指数仍低于阈值——
      // 二次 AI 味可能藏在 judge 盲区，按规则命中权重选段（至多 2 段）
      const hitsNow = match(curText);
      const linesMeta = [];
      let acc = 0;
      for (const l of lines) {
        linesMeta.push({ start: acc, end: acc + l.length });
        acc += l.length + 1;
      }
      const perLine = new Map();
      for (const h of hitsNow) {
        const li = linesMeta.findIndex((m) => h.start >= m.start && h.start < m.end);
        if (li >= 0) perLine.set(li, (perLine.get(li) || 0) + h.weight);
      }
      const fallback = [...perLine.entries()].sort((a, b) => b[1] - a[1]).slice(0, 2).map(([li]) => li);
      if (fallback.length === 0) break;
      lowIdx.push(...fallback);
    }
    const targetLines = lowIdx.map((idx) => ({ index: idx, start: 0, end: 0, text: lines[idx] }));
    const rN = await rewriteCall(curText, targetLines);

    // 拼回：仅替换目标行，达标段落逐字不变
    const outLines = [...lines];
    const replacement = rN.split('\n');
    lowIdx.forEach((lineIdx, k) => {
      outLines[lineIdx] = replacement[k] ?? replacement.join(' ');
    });
    const candidate = outLines.join('\n');

    const aN = await accept(candidate);
    iterations++;
    if (!aN.ok) { rolledBack = true; rollbackReason = aN.fail; break; }
    if (aN.score.index > best.index) best = { text: candidate, index: aN.score.index };
    const gain = aN.score.index - curIndex;
    curText = candidate;
    curIndex = aN.score.index;
    lastJudge = aN.judge;
    if (gain < profile.min_gain) break; // 提前停
  }

  const scoreAfter = realScore(best.text);
  return {
    polished_text: best.text,
    diff: buildDiff(text, best.text, match(text)),
    score: { before: scoreBefore.index, after: scoreAfter.index },
    iterations,
    profile: profile.id,
    rolled_back: rolledBack,
    rollback_reason: rollbackReason,
    hard_filter_removals: hardFilterRemovals,
    degraded,
  };
}
