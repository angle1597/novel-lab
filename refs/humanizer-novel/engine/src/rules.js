// 规则库加载与匹配（tasks 3.3/3.4）
// - loadRules: 加载 rules/patterns/*.yaml，编译正则，产出内容哈希版本号
// - loadModelProfiles: 加载 rules/models/*.yaml（emphasis 倍率）
// - matchRules: 纯函数匹配——对话豁免 / dialogue_only / boundary_guard / 模型加权
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import yaml from './vendor/js-yaml.mjs';
import { inDialogue } from './dialogue.js';

const MODEL_IDS = new Set(['gpt', 'claude', 'deepseek', 'qwen']);

function contentHash(inputs) {
  return crypto
    .createHash('md5')
    .update(inputs.join('\u0000'))
    .digest('hex')
    .slice(0, 8);
}

function compileRegexArray(arr, file, errors) {
  return (arr || []).map((p) => {
    try {
      return new RegExp(p, 'g');
    } catch (e) {
      errors.push({ file, message: `正则编译失败: ${p} (${e.message})` });
      return null;
    }
  }).filter(Boolean);
}

export function loadRules(rulesDir) {
  const errors = [];
  const files = fs
    .readdirSync(rulesDir)
    .filter((f) => /\.ya?ml$/i.test(f))
    .sort()
    .map((f) => path.join(rulesDir, f));
  const rules = [];
  for (const file of files) {
    const raw = fs.readFileSync(file, 'utf8');
    const doc = yaml.load(raw);
    if (!doc || typeof doc !== 'object') {
      errors.push({ file, message: '规则文件为空' });
      continue;
    }
    rules.push({
      id: doc.id,
      category: doc.category,
      models: Array.isArray(doc.models) ? doc.models : [],
      severity: doc.severity,
      hardFilter: doc.hard_filter === true,
      boundaryGuards: compileRegexArray(doc.boundary_guard, file, errors),
      dialogueOnly: doc.dialogue_only === true,
      boundary: doc.boundary || '',
      rewrite: doc.rewrite || '',
      examples: Array.isArray(doc.examples) ? doc.examples : [],
      patterns: compileRegexArray(doc.pattern, file, errors),
      file,
    });
  }
  if (errors.length > 0) {
    const err = new Error(`规则加载失败：${errors.map((e) => `[${e.file}] ${e.message}`).join('; ')}`);
    err.details = errors;
    throw err;
  }
  return { rules, version: contentHash(files.map((f) => fs.readFileSync(f, 'utf8'))) };
}

export function loadModelProfiles(modelsDir) {
  const files = fs
    .readdirSync(modelsDir)
    .filter((f) => /\.ya?ml$/i.test(f))
    .sort()
    .map((f) => path.join(modelsDir, f));
  const profiles = {};
  for (const file of files) {
    const doc = yaml.load(fs.readFileSync(file, 'utf8'));
    if (doc && doc.id) {
      profiles[doc.id] = doc;
    }
  }
  return { profiles, version: contentHash(files.map((f) => fs.readFileSync(f, 'utf8'))) };
}

function loadWordlistInternal(wordlistPath) {
  const doc = yaml.load(fs.readFileSync(wordlistPath, 'utf8'));
  const words = Array.isArray(doc.words) ? doc.words : [];
  return { words, version: contentHash([fs.readFileSync(wordlistPath, 'utf8')]) };
}

export { loadWordlistInternal as loadWordlist };

function sentenceIndexFor(pos, sentences) {
  // sentences 按 start 升序；线性扫描（指针由外层维护更优，这里二分即可）
  let lo = 0;
  let hi = sentences.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (sentences[mid].start <= pos) {
      ans = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans;
}

export function matchRules({ text, rules, sentences, dialogueSpans, sourceModel, modelProfiles, weights }) {
  const hits = [];
  const sourceRegistered = sourceModel && MODEL_IDS.has(sourceModel);
  const emphasisMap =
    sourceRegistered && modelProfiles && modelProfiles[sourceModel]
      ? modelProfiles[sourceModel].emphasis || {}
      : {};

  for (const rule of rules) {
    // 模型加权语义：命中源模型 1.0；标注了其他模型 0.4；models 为空的通用规则中性 1.0
    let modelWeight = 1.0;
    if (sourceRegistered && rule.models.length > 0) {
      modelWeight = rule.models.includes(sourceModel)
        ? weights.model_weight_matched
        : weights.model_weight_fallback;
    }
    const emphasis = emphasisMap[rule.category] ?? 1;
    const severityWeight = weights.severity_weights[rule.severity] ?? 1;

    for (const re of rule.patterns) {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(text)) !== null) {
        if (m[0].length === 0) { re.lastIndex++; continue; }
        const si = sentenceIndexFor(m.index, sentences);
        const sentence = si >= 0 ? sentences[si] : null;
        const inDlg = inDialogue(m.index, dialogueSpans);

        if (rule.dialogueOnly) {
          if (!inDlg) continue;               // 对话专用规则：只计对话内
        } else if (inDlg) {
          continue;                            // 通用规则：对话豁免
        }

        // 保留边界的机械判定：boundary_guard 命中所在句则豁免
        const context = sentence ? sentence.text : text.slice(Math.max(0, m.index - 40), m.index + m[0].length + 40);
        if (rule.boundaryGuards.length > 0 && rule.boundaryGuards.some((g) => g.test(context))) {
          continue;
        }

        hits.push({
          rule_id: rule.id,
          category: rule.category,
          severity: rule.severity,
          start: m.index,
          end: m.index + m[0].length,
          snippet: m[0],
          sentence_index: si,
          in_dialogue: inDlg,
          weight: severityWeight * modelWeight * emphasis,
        });
      }
    }
  }
  hits.sort((a, b) => a.start - b.start || a.rule_id.localeCompare(b.rule_id));
  return hits;
}
