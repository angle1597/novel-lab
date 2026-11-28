import fs from 'node:fs';
import path from 'node:path';
import yaml from '../engine/src/vendor/js-yaml.mjs';

const CATEGORIES = [
  'sweep-transition', // 套路转折
  'quant-metaphor',   // 量化比喻
  'hedge-modifier',   // 模糊修饰
  'idiom-pileup',     // 成语堆砌
  'preach-ending',    // 说教升华
  'summary-tell',     // 总结式心理描写
  'dialogue-stiff',   // 对话念稿腔（对话专用：dialogue_only=true，不受对话豁免约束）
];
const MODELS = ['gpt', 'claude', 'deepseek', 'qwen'];
const SEVERITIES = ['high', 'medium', 'low'];
const ID_RE = /^P-[A-Z]+-\d{3}$/;

function listYamlFiles(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => /\.ya?ml$/i.test(f))
    .map((f) => path.join(dir, f))
    .sort();
}

function readYaml(file, errors) {
  try {
    return yaml.load(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    errors.push({ file, message: `YAML 解析失败: ${e.message}` });
    return undefined;
  }
}

function isNonEmptyString(v) {
  return typeof v === 'string' && v.trim().length > 0;
}

function validRegexArray(v) {
  return Array.isArray(v) && v.length > 0 && v.every((p) => {
    if (!isNonEmptyString(p)) return false;
    try { new RegExp(p); return true; } catch { return false; }
  });
}

function validateRule(doc, file, seen, errors) {
  if (doc === null || typeof doc !== 'object') {
    errors.push({ file, message: '规则文件内容为空或不是对象' });
    return;
  }
  const id = typeof doc.id === 'string' ? doc.id : '(缺少 id)';

  if (!isNonEmptyString(doc.id) || !ID_RE.test(doc.id)) {
    errors.push({ file, message: `${id}: id 必须匹配 P-XXX-001 格式` });
  }
  if (seen.has(doc.id)) {
    errors.push({ file, message: `规则 id ${doc.id} 重复（同时见于 ${seen.get(doc.id)} 与 ${file}）` });
  } else {
    seen.set(doc.id, file);
  }

  if (!CATEGORIES.includes(doc.category)) {
    errors.push({ file, message: `${id}: category 非法（${doc.category}），允许值: ${CATEGORIES.join('/')}` });
  }
  if (!SEVERITIES.includes(doc.severity)) {
    errors.push({ file, message: `${id}: severity 非法（${doc.severity}），允许值: ${SEVERITIES.join('/')}` });
  }

  if (!Array.isArray(doc.models)) {
    errors.push({ file, message: `${id}: models 必须是数组（可为空）` });
  } else {
    for (const m of doc.models) {
      if (!MODELS.includes(m)) {
        errors.push({ file, message: `${id}: models 含未注册模型「${m}」，允许值: ${MODELS.join('/')}` });
      }
    }
  }

  if (!validRegexArray(doc.pattern)) {
    errors.push({ file, message: `${id}: pattern 必须是非空的正则字符串数组（含无法编译项）` });
  }

  if (doc.hard_filter !== undefined && typeof doc.hard_filter !== 'boolean') {
    errors.push({ file, message: `${id}: hard_filter 必须是布尔值` });
  }
  if (doc.hard_filter === true && !validRegexArray(doc.boundary_guard)) {
    errors.push({ file, message: `${id}: hard_filter=true 时必须提供 boundary_guard（非空正则数组）` });
  }
  if (doc.boundary_guard !== undefined && !validRegexArray(doc.boundary_guard)) {
    errors.push({ file, message: `${id}: boundary_guard 必须是非空的正则字符串数组` });
  }

  if (doc.dialogue_only !== undefined && typeof doc.dialogue_only !== 'boolean') {
    errors.push({ file, message: `${id}: dialogue_only 必须是布尔值` });
  }
  if (doc.dialogue_only === true && doc.category !== 'dialogue-stiff') {
    errors.push({ file, message: `${id}: dialogue_only=true 仅允许 dialogue-stiff 类规则使用` });
  }

  if (!isNonEmptyString(doc.boundary)) {
    errors.push({ file, message: `${id}: boundary（保留边界）必须是非空字符串` });
  }
  if (!isNonEmptyString(doc.rewrite)) {
    errors.push({ file, message: `${id}: rewrite（改写动作）必须是非空字符串` });
  }

  const ex = doc.examples;
  if (!Array.isArray(ex) || ex.length === 0) {
    errors.push({ file, message: `${id}: examples 必须是非空数组` });
  } else {
    ex.forEach((item, i) => {
      if (!item || !isNonEmptyString(item.before) || !isNonEmptyString(item.after)) {
        errors.push({ file, message: `${id}: examples[${i}] 必须含非空 before/after` });
      }
    });
  }
}

function validateProfiles(profilesDir, errors) {
  const files = listYamlFiles(profilesDir);
  if (files.length === 0) {
    errors.push({ file: profilesDir, message: 'profiles 目录为空，至少需要 basic 与 deep 两个档位' });
    return;
  }
  for (const file of files) {
    const doc = readYaml(file, errors);
    if (doc === null || typeof doc !== 'object') {
      errors.push({ file, message: 'profile 文件内容为空或不是对象' });
      continue;
    }
    if (!isNonEmptyString(doc.id)) {
      errors.push({ file, message: 'profile 缺少 id' });
    }
    if (!Number.isInteger(doc.threshold) || doc.threshold < 0 || doc.threshold > 100) {
      errors.push({ file, message: `profile ${doc.id || '?'}: threshold 必须是 0-100 整数（当前 ${doc.threshold}）` });
    }
    if (!Number.isInteger(doc.max_rewrites) || doc.max_rewrites < 0) {
      errors.push({ file, message: `profile ${doc.id || '?'}: max_rewrites 必须是 ≥0 整数` });
    }
    if (typeof doc.min_gain !== 'number' || doc.min_gain <= 0) {
      errors.push({ file, message: `profile ${doc.id || '?'}: min_gain 必须是正数` });
    }
  }
}

function validateWeights(weightsPath, errors) {
  if (!fs.existsSync(weightsPath)) {
    errors.push({ file: weightsPath, message: 'weights 配置文件不存在' });
    return;
  }
  let w;
  try {
    w = JSON.parse(fs.readFileSync(weightsPath, 'utf8'));
  } catch (e) {
    errors.push({ file: weightsPath, message: `weights JSON 解析失败: ${e.message}` });
    return;
  }
  const sum = (w.w1 ?? 0) + (w.w2 ?? 0) + (w.w3 ?? 0);
  if (Math.abs(sum - 1) > 0.001) {
    errors.push({ file: weightsPath, message: `w1(${w.w1}) + w2(${w.w2}) + w3(${w.w3}) = ${sum}，必须等于 1` });
  }
  for (const k of ['K1', 'K2', 'K3']) {
    if (typeof w[k] !== 'number' || w[k] <= 0) {
      errors.push({ file: weightsPath, message: `${k} 必须是正数` });
    }
  }
  const caps = w.penalty_caps || {};
  for (const k of ['p1', 'p2', 'p3']) {
    if (typeof caps[k] !== 'number' || caps[k] <= 0) {
      errors.push({ file: weightsPath, message: `penalty_caps.${k} 必须是正数` });
    }
  }
  if (typeof w.cv_ref !== 'number' || w.cv_ref < 0 || w.cv_ref > 2) {
    errors.push({ file: weightsPath, message: `cv_ref 必须在 0-2 之间` });
  }
  if (typeof w.model_weight_matched !== 'number' || w.model_weight_matched <= 0 || w.model_weight_matched > 1) {
    errors.push({ file: weightsPath, message: 'model_weight_matched 必须在 (0, 1] 区间' });
  }
  if (typeof w.model_weight_fallback !== 'number' || w.model_weight_fallback <= 0 || w.model_weight_fallback >= 1) {
    errors.push({ file: weightsPath, message: 'model_weight_fallback 必须在 (0, 1) 区间（须小于 matched）' });
  }
  if (w.model_weight_fallback >= (w.model_weight_matched ?? 1)) {
    errors.push({ file: weightsPath, message: 'model_weight_fallback 必须小于 model_weight_matched' });
  }
  const sw = w.severity_weights || {};
  for (const k of SEVERITIES) {
    if (typeof sw[k] !== 'number' || sw[k] <= 0) {
      errors.push({ file: weightsPath, message: `severity_weights.${k} 必须是正数` });
    }
  }
}

export function validateRules({ rulesDir, profilesDir, weightsPath }) {
  const errors = [];
  const seen = new Map();
  let ruleCount = 0;

  for (const file of listYamlFiles(rulesDir)) {
    ruleCount++;
    const doc = readYaml(file, errors);
    if (doc === undefined) continue;
    validateRule(doc, file, seen, errors);
  }
  if (ruleCount === 0) {
    errors.push({ file: rulesDir, message: '规则目录为空，至少需要 1 条规则' });
  }

  validateProfiles(profilesDir, errors);
  validateWeights(weightsPath, errors);

  return { ok: errors.length === 0, errors, ruleCount };
}

function main() {
  const args = process.argv.slice(2);
  const get = (name, def) => {
    const i = args.indexOf(name);
    return i >= 0 && args[i + 1] ? args[i + 1] : def;
  };
  const rulesDir = get('--rules', 'rules/patterns');
  const profilesDir = get('--profiles', 'rules/profiles');
  const weightsPath = get('--weights', 'engine/config/weights.json');

  const { ok, errors, ruleCount } = validateRules({ rulesDir, profilesDir, weightsPath });
  if (ok) {
    console.log(`校验通过：${ruleCount} 条规则、profiles 与 weights 配置均合法`);
    return;
  }
  console.error(`校验失败，共 ${errors.length} 个问题：`);
  for (const e of errors) {
    console.error(`  [${path.relative(process.cwd(), e.file)}] ${e.message}`);
  }
  process.exit(1);
}

if (process.argv[1] && process.argv[1].endsWith('validate-rules.js')) {
  main();
}
