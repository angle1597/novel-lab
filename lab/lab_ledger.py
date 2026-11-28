"""LiteLLM 回调：每次请求记一行 JSON（模型组、实际模型、成败、token、耗时）到 $LEDGER。不记录内容与密钥。"""
import os, json, time
from litellm.integrations.custom_logger import CustomLogger
P = os.getenv("LEDGER", "/tmp/ledger.jsonl")
def _w(kw, resp, st, et, ok):
    try:
        lp = kw.get("litellm_params") or {}; md = lp.get("metadata") or {}
        u = getattr(resp, "usage", None) if ok else None
        e = kw.get("exception")
        row = {"t": time.time(), "ok": ok, "group": md.get("model_group"), "model": kw.get("model"),
               "secs": round((et - st).total_seconds(), 1) if st and et else None,
               "in": getattr(u, "prompt_tokens", None), "out": getattr(u, "completion_tokens", None),
               "err": (type(e).__name__ + ":" + str(getattr(e, "status_code", ""))) if e else None}
        open(P, "a").write(json.dumps(row) + "\n")
    except Exception:
        pass
class Ledger(CustomLogger):
    async def async_log_success_event(self, kw, resp, st, et): _w(kw, resp, st, et, True)
    async def async_log_failure_event(self, kw, resp, st, et): _w(kw, resp, st, et, False)
    def log_success_event(self, kw, resp, st, et): _w(kw, resp, st, et, True)
    def log_failure_event(self, kw, resp, st, et): _w(kw, resp, st, et, False)
ledger = Ledger()
