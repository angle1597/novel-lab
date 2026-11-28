// 评分核心（自 score.js 抽出，供短文本与长文本分块两条路径共用）
// 确定性承诺：同输入（text + sourceModel + 规则库版本）输出逐字节一致
import fs from 'node:fs';
import crypto from 'node:crypto';
import { splitSentences } from './segment.js';
import { findDialogueSpans } from './dialogue.js';
import { loadRules, loadModelProfiles, loadWordlist, matchRules } from './rules.js';
import { sentenceCv, countModifierHits } from './metrics.js';
import { composeIndex } from './compose.js';

export const MAX_CHARS = 20000;

const DEFAULTS = {
  rulesDir: 'rules/patterns',
  modelsDir: 'rules/models',
  wordlistPath: 'rules/wordlists/modifiers.yaml',
  weightsPath: 'engine/config/weights.json',
};

export function mergeDefaults(opts = {}) {
  return { ...DEFAULTS, ...opts };
}

export function charCountOf(text) {
  let n = 0;
  for (const ch of text) {
    if (!/\s/.test(ch)) n++;
  }
  return n;
}

// 一次性加载规则/模型档案/词表/权重（长文本分块评分时只加载一次）
export function loadScoringAssets(o) {
  const { rules, version: rulesVersion } = loadRules(o.rulesDir);
  const { profiles: modelProfiles, version: modelsVersion } = loadModelProfiles(o.modelsDir);
  const { words, version: wordlistVersion } = loadWordlist(o.wordlistPath);
  const weightsRaw = fs.readFileSync(o.weightsPath, 'utf8');
  const weights = JSON.parse(weightsRaw);
  const weightsVersion = crypto
    .createHash('md5')
    .update(weightsRaw)
    .digest('hex')
    .slice(0, 8);
  return {
    rules,
    rulesVersion,
    modelProfiles,
    modelsVersion,
    words,
    wordlistVersion,
    weights,
    weightsVersion,
  };
}

// 单段文本评分（纯函数，除资源加载外无 I/O）
export function scoreWithLoaded(text, loaded, sourceModel = null) {
  const { rules, modelProfiles, words, weights } = loaded;

  const sentences = splitSentences(text);
  const dialogueSpans = findDialogueSpans(text);

  const hits = matchRules({
    text,
    rules,
    sentences,
    dialogueSpans,
    sourceModel,
    modelProfiles,
    weights,
  });

  const weightedHitSum = hits.reduce((acc, h) => acc + h.weight, 0);
  const modifierCount = countModifierHits(text, words, dialogueSpans);
  const cv = sentenceCv(sentences);
  const chars = charCountOf(text);

  const { index, parts } = composeIndex({
    weightedHitSum,
    charCount: chars,
    modifierCount,
    cv,
    weights,
  });

  return {
    index,
    parts,
    hits,
    weightedHitSum,
    modifierCount,
    cv,
    chars,
    sentenceCount: sentences.length,
  };
}
