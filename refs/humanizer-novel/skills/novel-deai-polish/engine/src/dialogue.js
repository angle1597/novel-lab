// 对话区间检测：引号配对栈扫描（design D3/D8）
// 开引号：" 「 『 【 "（ASCII 直引号，自配对 toggle）；闭引号：" 」 』 】
// 未闭合引号：区间延伸到当前行行尾（网文一行一段对话的版式约定）
const OPEN = new Set(['\u201c', '\u300c', '\u300e', '\u3010', '\u0022']); // " 「 『 【 "
const CLOSE = new Set(['\u201d', '\u300d', '\u300f', '\u3011', '\u0022']); // " 」 』 】 "
const PAIRS = { '\u201d': '\u201c', '\u300d': '\u300c', '\u300f': '\u300e', '\u3011': '\u3010', '\u0022': '\u0022' };

export function findDialogueSpans(text) {
  const spans = [];
  if (typeof text !== 'string' || text.length === 0) return spans;
  const stack = []; // { quote, start }
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (OPEN.has(ch)) {
      stack.push({ quote: ch, start: i });
    } else if (CLOSE.has(ch)) {
      const open = PAIRS[ch];
      // 从栈顶找最近的同类开引号；不匹配的闭引号忽略
      let idx = -1;
      for (let k = stack.length - 1; k >= 0; k--) {
        if (stack[k].quote === open) { idx = k; break; }
      }
      if (idx === -1) continue;
      // 弹出该层及以上（嵌套外层覆盖内层：只保留最外层区间）
      const frame = stack[idx];
      stack.length = idx;
      spans.push({ start: frame.start, end: i + 1 });
    }
  }
  // 未闭合的开引号：延伸到行尾（不含换行符）
  for (const frame of stack) {
    let end = text.indexOf('\n', frame.start + 1);
    if (end === -1) end = text.length;
    spans.push({ start: frame.start, end });
  }
  spans.sort((a, b) => a.start - b.start || b.end - a.end);
  // 嵌套引号：只保留外层区间（内层被外层完全包含时丢弃）
  const merged = [];
  for (const s of spans) {
    const last = merged[merged.length - 1];
    if (last && s.start >= last.start && s.end <= last.end) continue;
    merged.push(s);
  }
  return merged;
}

export function inDialogue(pos, spans) {
  for (const s of spans) {
    if (pos >= s.start && pos < s.end) return true;
    if (s.start > pos) break;
  }
  return false;
}
