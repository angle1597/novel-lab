// 硬过滤（tasks 6.1，design D2）：仅 hard_filter:true 规则参与
// 对话引号内无条件跳过；boundary_guard 命中所在句则豁免
// 只做删除（删除不产生新措辞，design D9）
import { splitSentences } from './src/segment.js';

function sentenceContextFor(pos, sentences) {
  let lo = 0;
  let hi = sentences.length - 1;
  let ans = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (sentences[mid].start <= pos) {
      ans = sentences[mid];
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans;
}

export function applyHardFilter({ text, rules, dialogueSpans }) {
  const hardRules = rules.filter((r) => r.hardFilter);
  const sentences = splitSentences(text);
  const removals = [];
  const cutSpans = [];

  const inDialogue = (pos) => (dialogueSpans || []).some((s) => pos >= s.start && pos < s.end);

  for (const rule of hardRules) {
    for (const re of rule.patterns) {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(text)) !== null) {
        if (m[0].length === 0) { re.lastIndex++; continue; }
        if (inDialogue(m.index)) continue;
        const sentence = sentenceContextFor(m.index, sentences);
        const context = sentence ? sentence.text : text.slice(m.index, m.index + 80);
        if (rule.boundaryGuards.length > 0 && rule.boundaryGuards.some((g) => g.test(context))) continue;
        cutSpans.push({ start: m.index, end: m.index + m[0].length, rule_id: rule.id, snippet: m[0] });
      }
    }
  }

  cutSpans.sort((a, b) => a.start - b.start);
  // 重叠区间去重（保留先出现的）
  const deduped = [];
  for (const s of cutSpans) {
    const last = deduped[deduped.length - 1];
    if (last && s.start < last.end) continue;
    deduped.push(s);
  }
  // 从后往前切
  let cleaned = text;
  for (let i = deduped.length - 1; i >= 0; i--) {
    const s = deduped[i];
    cleaned = cleaned.slice(0, s.start) + cleaned.slice(s.end);
  }
  return { text: cleaned, removals: deduped.map(({ start, end, rule_id, snippet }) => ({ start, end, rule_id, snippet })) };
}
