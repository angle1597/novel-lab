// LLM provider adapter（tasks 5.1）：OpenAI 兼容 chat/completions
// 错误分类：HTTP_ERROR / TIMEOUT / NETWORK（统一 LlmError）
import fs from 'node:fs';

export class LlmError extends Error {
  constructor(code, message, info = {}) {
    super(message || code);
    this.name = 'LlmError';
    this.code = code;
    this.info = info;
  }
}

export function createProvider({ baseURL, apiKey, model, timeoutMs = 60000, fetchImpl = globalThis.fetch }) {
  const endpoint = baseURL.replace(/\/+$/, '') + '/chat/completions';
  return {
    async chat({ messages, temperature = 0, jsonMode = false, model: modelOverride }) {
      // stream:false 必须显式声明——部分网关（如 kso codeplan）默认走 SSE 流式
      // model 支持按调用覆盖（校准脚本多模型采样依赖此行为）
      const body = { model: modelOverride ?? model, messages, temperature, stream: false };
      if (jsonMode) body.response_format = { type: 'json_object' };

      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      let res;
      try {
        res = await fetchImpl(endpoint, {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            ...(apiKey ? { authorization: `Bearer ${apiKey}` } : {}),
          },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
      } catch (e) {
        if (controller.signal.aborted) throw new LlmError('TIMEOUT', `LLM 请求超时（${timeoutMs}ms）`);
        throw new LlmError('NETWORK', `LLM 网络错误: ${e.message}`, { cause: e.message });
      } finally {
        clearTimeout(timer);
      }

      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new LlmError('HTTP_ERROR', `LLM HTTP ${res.status}`, { status: res.status, body: text.slice(0, 500) });
      }
      const data = await res.json().catch(() => {
        throw new LlmError('HTTP_ERROR', 'LLM 响应不是合法 JSON', { status: res.status });
      });
      const content = data?.choices?.[0]?.message?.content;
      if (typeof content !== 'string') {
        throw new LlmError('HTTP_ERROR', 'LLM 响应缺少 choices[0].message.content', { status: res.status });
      }
      return { content };
    },

    // embeddings（OpenAI 兼容 /embeddings）：离线校准用（eval 7.3），不进线上管线
    async embed({ input, model }) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      let res;
      try {
        res = await fetchImpl(endpoint.replace('/chat/completions', '/embeddings'), {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            ...(apiKey ? { authorization: `Bearer ${apiKey}` } : {}),
          },
          body: JSON.stringify({ model, input }),
          signal: controller.signal,
        });
      } catch (e) {
        if (controller.signal.aborted) throw new LlmError('TIMEOUT', `embedding 请求超时（${timeoutMs}ms）`);
        throw new LlmError('NETWORK', `embedding 网络错误: ${e.message}`, { cause: e.message });
      } finally {
        clearTimeout(timer);
      }
      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new LlmError('HTTP_ERROR', `embedding HTTP ${res.status}`, { status: res.status, body: text.slice(0, 500) });
      }
      const data = await res.json().catch(() => {
        throw new LlmError('HTTP_ERROR', 'embedding 响应不是合法 JSON', { status: res.status });
      });
      const vector = data?.data?.[0]?.embedding;
      if (!Array.isArray(vector)) throw new LlmError('HTTP_ERROR', 'embedding 响应缺少 data[0].embedding', { status: res.status });
      return vector;
    },
  };
}

// 配置：文件为底、env 覆盖；apiKey 只从环境读取，绝不落盘
export function loadLlmConfig({ env = process.env, configPath } = {}) {
  let file = {};
  if (configPath && fs.existsSync(configPath)) {
    file = JSON.parse(fs.readFileSync(configPath, 'utf8'));
  }
  const cfg = {
    baseURL: env.DEO_LLM_BASEURL ?? env.DEAI_LLM_BASEURL ?? file.baseURL ?? 'https://api.deepseek.com',
    model: env.DEAI_LLM_MODEL ?? file.model ?? 'deepseek-chat',
    timeoutMs: Number(env.DEAI_LLM_TIMEOUT ?? file.timeoutMs ?? 60000),
    rewriteTemperature: Number(file.rewriteTemperature ?? 0.7),
    judgeTemperature: Number(file.judgeTemperature ?? 0),
    apiKey: env.DEAI_LLM_API_KEY ?? '',
  };
  cfg.hasApiKey = cfg.apiKey.length > 0;
  return cfg;
}
