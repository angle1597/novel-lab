// structure judge（LLM 结构评审层）
// 两级：级1=分块评审（长文本，抽样均匀覆盖），级2=全局综合（短文本仅此级）
// 可审计承诺：每个维度必须给逐字证据，引擎做包含校验，编造证据的维度作废
// 降级承诺：调用失败重试一次，再失败 degraded=true，纯确定性结果不受影响
import fs from 'node:fs';
import crypto from 'node:crypto';

export const STRUCTURE_DIMENSIONS = ['frame-symmetry', 'theme-stating', 'info-dump-dialogue', 'scene-uniformity'];

function extractJsonBlock(content) {
  const fence = content.match(/```(?:json)?\s*([\s\S]*?)```/);
  const raw = fence ? fence[1].trim() : content;
  const start = raw.indexOf('{');
  const end = raw.lastIndexOf('}');
  if (start !== -1 && end > start) return raw.slice(start, end + 1);
  return raw.trim();
}

// 证据校验：逐字包含（空白不敏感）；通过返回 true
export function evidenceVerified(evidence, sourceText) {
  if (typeof evidence !== 'string' || evidence.trim().length === 0) return false;
  const squeeze = (s) => s.replace(/\s+/g, '');
  return sourceText.includes(evidence.trim()) || squeeze(sourceText).includes(squeeze(evidence));
}

export function parseStructureJson(content, sourceText = null) {
  const obj = JSON.parse(extractJsonBlock(content));
  if (!obj || !Array.isArray(obj.dimensions)) {
    throw new Error('structure judge 输出缺少 dimensions 数组');
  }
  const dimensions = [];
  const rejected = [];
  for (const d of obj.dimensions) {
    if (typeof d.id !== 'string' || typeof d.score !== 'number') {
      throw new Error('dimension 条目缺少 id/score 数值');
    }
    const ok = sourceText === null ? true : evidenceVerified(d.evidence, sourceText);
    if (ok) {
      dimensions.push({
        id: d.id,
        score: Math.max(0, Math.min(10, d.score)),
        evidence: String(d.evidence ?? ''),
        note: String(d.note ?? ''),
        evidence_verified: true,
      });
    } else {
      rejected.push({ id: d.id, score: d.score, evidence: String(d.evidence ?? ''), reason: 'evidence_not_in_text' });
    }
  }
  return { dimensions, rejected, overall_note: String(obj.overall_note ?? '') };
}

// 单次评审：解析失败或供应商报错（如网关 504/json_mode 不支持）重试一次，再失败降级（与 judge.js 的 D4 路径一致）
export async function structureJudgeWithDegrade({ provider, messages, temperature = 0, sourceText = null }) {
  for (let attempt = 0; attempt < 2; attempt++) {
    let content;
    try {
      const res = await provider.chat({ messages, temperature, jsonMode: true });
      content = res.content;
    } catch (e) {
      if (attempt === 1) return { judge: null, degraded: true, raw: '', error: e.message };
      continue;
    }
    try {
      return { judge: parseStructureJson(content, sourceText), degraded: false, raw: content };
    } catch (e) {
      if (attempt === 1) return { judge: null, degraded: true, raw: content, error: e.message };
    }
  }
  /* 不可达 */
}

function systemOf(promptPath) {
  return fs.readFileSync(promptPath, 'utf8');
}

// 级1：单块评审
export function buildChunkJudgeMessages({ chunkText, promptPath }) {
  return [
    { role: 'system', content: systemOf(promptPath) },
    { role: 'user', content: `【待评文本块】\n${chunkText}\n\n请按系统要求输出严格 JSON。` },
  ];
}

// 级2：全局综合——输入为各块维度摘要 + 确定性统计 + 短文本则直接给全文
export function buildGlobalJudgeMessages({ text, chunkSummaries, stats, promptPath }) {
  const sections = [];
  if (text) sections.push(`【全文】\n${text}`);
  if (chunkSummaries && chunkSummaries.length > 0) {
    sections.push(
      `【分块评审摘要】\n${chunkSummaries
        .map(
          (c) =>
            `块${c.seq}（index=${c.index}）：` +
            c.dimensions.map((d) => `${d.id}=${d.score}`).join(', ') +
            (c.overall_note ? `；备注：${c.overall_note}` : ''),
        )
        .join('\n')}`,
    );
  }
  if (stats) sections.push(`【确定性统计】\n${JSON.stringify(stats)}`);
  sections.push('请综合以上信息，输出严格 JSON。');
  return [
    { role: 'system', content: systemOf(promptPath) },
    { role: 'user', content: sections.join('\n\n') },
  ];
}

// prompt 版本戳（内容哈希，进输出可对账）
export function promptVersion(promptPath) {
  return crypto.createHash('md5').update(fs.readFileSync(promptPath, 'utf8')).digest('hex').slice(0, 8);
}
