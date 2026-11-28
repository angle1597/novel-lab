// mock provider（tasks 5.5）：管线测试专用，绝不触网
// responder：字符串数组（按调用顺序返回）或 (req, index) => string
export function createMockProvider(responder) {
  const calls = [];
  return {
    calls,
    async chat(req) {
      const index = calls.length;
      calls.push(req);
      const content = Array.isArray(responder) ? responder[index] : responder(req, index);
      return { content };
    },
  };
}
