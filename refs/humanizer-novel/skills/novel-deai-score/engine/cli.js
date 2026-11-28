#!/usr/bin/env node
// score CLI（tasks 3.7 + 长文本 + LLM 结构评审）
// node engine/cli.js <file> [--model deepseek] [--llm-judge]
// 输出 JSON；exit 0 评分成功 / exit 2 结构化错误 / exit 1 用法错误
import fs from 'node:fs';
import path from 'node:path';
import { scoreText } from './src/score.js';
import { scoreTextWithJudge } from './src/score-llm.js';
import { createProvider, loadLlmConfig } from './src/llm/adapter.js';

async function main() {
  const args = process.argv.slice(2);
  const file = args.find((a) => !a.startsWith('--'));
  if (!file) {
    console.error(JSON.stringify({ error: { code: 'USAGE', message: '用法: node engine/cli.js <file> [--model deepseek] [--llm-judge]' } }));
    process.exit(1);
  }
  const get = (name) => {
    const i = args.indexOf(name);
    return i >= 0 && args[i + 1] && !args[i + 1].startsWith('--') ? args[i + 1] : undefined;
  };
  const has = (name) => args.includes(name);
  const model = get('--model');
  const wantLlmJudge = has('--llm-judge');
  // 默认路径以仓库根为基准（CLI 位于 engine/ 下，根为其上一级）
  const root = path.resolve(import.meta.dirname, '..');
  const paths = {
    rulesDir: path.join(root, 'rules/patterns'),
    modelsDir: path.join(root, 'rules/models'),
    wordlistPath: path.join(root, 'rules/wordlists/modifiers.yaml'),
    weightsPath: path.join(root, 'engine/config/weights.json'),
  };
  const text = fs.readFileSync(path.resolve(file), 'utf8');

  let result;
  if (wantLlmJudge) {
    const cfg = loadLlmConfig({ env: process.env });
    const structurePromptPath = path.join(root, 'prompts/structure-judge.md');
    if (!cfg.hasApiKey) {
      process.stderr.write('[deai] 未设置 DEAI_LLM_API_KEY，--llm-judge 降级为纯确定性评分\n');
      result = { ...scoreText(text, { sourceModel: model ?? null, ...paths }), llm_judge: { enabled: false, skipped: true, reason: 'no_api_key' } };
    } else {
      result = await scoreTextWithJudge(text, {
        scoreTextFn: scoreText,
        provider: createProvider({ baseURL: cfg.baseURL, apiKey: cfg.apiKey, model: cfg.model, timeoutMs: cfg.timeoutMs }),
        modelId: cfg.model,
        structurePromptPath,
        judgeTemperature: cfg.judgeTemperature,
        sourceModel: model ?? null,
        weightsRaw: fs.readFileSync(paths.weightsPath, 'utf8'),
        ...paths,
      });
    }
  } else {
    result = scoreText(text, { sourceModel: model ?? null, ...paths });
  }

  if (result.error) {
    console.log(JSON.stringify(result, null, 2));
    process.exit(2);
  }
  console.log(JSON.stringify(result, null, 2));
  process.exit(0);
}

main().catch((e) => {
  console.error(JSON.stringify({ error: { code: 'FATAL', message: e.message } }));
  process.exit(2);
});
