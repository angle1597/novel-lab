// judge（tasks 5.3）：质量门评审消息构造、严格 JSON 解析、重试与降级
import fs from 'node:fs';

export class JudgeParseError extends Error {
  constructor(message) {
    super(message);
    this.name = 'JudgeParseError';
  }
}

export function buildJudgeMessages({ original, rewritten, judgePromptPath }) {
  const system = fs.readFileSync(judgePromptPath, 'utf8');
  const user = `【原文】\n${original}\n\n【改写稿】\n${rewritten}\n\n请按系统要求输出严格 JSON。`;
  return { system, user };
}

export function extractJsonBlock(content) {
  const fence = content.match(/```(?:json)?\s*([\s\S]*?)```/);
  if (fence) return fence[1].trim();
  const start = content.indexOf('{');
  const end = content.lastIndexOf('}');
  if (start !== -1 && end > start) return content.slice(start, end + 1);
  return content.trim();
}

export function parseJudgeJson(content) {
  let obj;
  try {
    obj = JSON.parse(extractJsonBlock(content));
  } catch (e) {
    throw new JudgeParseError(`judge 输出不是合法 JSON: ${e.message}`);
  }
  if (!obj || typeof obj !== 'object') throw new JudgeParseError('judge 输出不是对象');
  if (!Array.isArray(obj.paragraphs)) throw new JudgeParseError('judge 缺少 paragraphs 数组');
  for (const p of obj.paragraphs) {
    if (typeof p.index !== 'number' || typeof p.score !== 'number') {
      throw new JudgeParseError('paragraphs 条目缺少 index/score 数值');
    }
  }
  if (typeof obj.fidelity_ok !== 'boolean') throw new JudgeParseError('judge 缺少 fidelity_ok 布尔值');
  if (!Array.isArray(obj.entities_missing)) obj.entities_missing = [];
  if (!Array.isArray(obj.entities_renamed)) obj.entities_renamed = [];
  if (typeof obj.drift_notes !== 'string') obj.drift_notes = '';
  return obj;
}

// 一次评审调用：解析失败或供应商报错（如网关不支持 json_mode）自动重试一次，再失败降级（design D4 降级路径）
export async function judgeWithDegrade({ provider, original, rewritten, judgePromptPath, judgeTemperature = 0 }) {
  const { system, user } = buildJudgeMessages({ original, rewritten, judgePromptPath });
  const messages = [
    { role: 'system', content: system },
    { role: 'user', content: user },
  ];
  let lastError = '';
  for (let attempt = 0; attempt < 2; attempt++) {
    let content;
    try {
      const res = await provider.chat({ messages, temperature: judgeTemperature, jsonMode: true });
      content = res.content;
    } catch (e) {
      lastError = e.message;
      if (attempt === 1) return { judge: null, degraded: true, raw: '', error: lastError };
      continue;
    }
    try {
      return { judge: parseJudgeJson(content), degraded: false, raw: content };
    } catch (e) {
      lastError = e.message;
      if (attempt === 1) return { judge: null, degraded: true, raw: content, error: lastError };
    }
  }
  /* 不可达 */
}
