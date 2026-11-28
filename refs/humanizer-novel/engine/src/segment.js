// 分句模块：确定性正则切分（design D3）
// 切分符：。！？…；与换行；空段过滤；length 为去空白字符数
const SPLIT_RE = /[。！？…；\n]+/;

export function splitSentences(text) {
  if (typeof text !== 'string' || text.length === 0) return [];
  const sentences = [];
  let start = 0;
  let m;
  const re = new RegExp(SPLIT_RE.source, 'g');
  const push = (raw) => {
    // 计算去空白后的实际内容范围（压缩首尾空白）
    const trimmedStart = raw.length - raw.replace(/^\s+/, '').length;
    const content = raw.trim();
    if (content.length === 0) return;
    const s = start + trimmedStart;
    sentences.push({
      text: content,
      start: s,
      end: s + content.length,
      length: [...content].filter((c) => !/\s/.test(c)).length,
    });
  };
  while ((m = re.exec(text)) !== null) {
    push(text.slice(start, m.index));
    start = m.index + m[0].length;
  }
  push(text.slice(start));
  return sentences;
}
