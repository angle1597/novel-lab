// extract（tasks 5.4）：实体保护词表提取，解析失败重试一次后降级为空表
import fs from 'node:fs';

export function buildExtractMessages({ text, extractPromptPath }) {
  const system = fs.readFileSync(extractPromptPath, 'utf8');
  const user = `【待提取文本】\n${text}`;
  return { system, user };
}

export function parseExtractJson(content) {
  const start = content.indexOf('{');
  const end = content.lastIndexOf('}');
  const sliced = start !== -1 && end > start ? content.slice(start, end + 1) : content;
  const obj = JSON.parse(sliced);
  if (!obj || !Array.isArray(obj.entities)) throw new Error('extract 缺少 entities 数组');
  if (!obj.entities.every((e) => typeof e === 'string')) throw new Error('entities 必须是字符串数组');
  return { entities: obj.entities.filter((e) => e.trim().length > 0) };
}

export async function extractEntitiesWithDegrade({ provider, text, extractPromptPath, temperature = 0 }) {
  const { system, user } = buildExtractMessages({ text, extractPromptPath });
  const messages = [
    { role: 'system', content: system },
    { role: 'user', content: user },
  ];
  for (let attempt = 0; attempt < 2; attempt++) {
    let content;
    try {
      const res = await provider.chat({ messages, temperature, jsonMode: true });
      content = res.content;
    } catch {
      if (attempt === 1) return { entities: [], degraded: true };
      continue;
    }
    try {
      return { ...parseExtractJson(content), degraded: false };
    } catch {
      if (attempt === 1) return { entities: [], degraded: true };
    }
  }
  /* 不可达 */
}
