"""DeepSeek credentials, transport, output normalization, and estimate pricing."""

import json
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from input_values import cut, to_int


AI_URL = "https://api.deepseek.com/chat/completions"
AI_DEFAULT_MODEL = "deepseek-flash"
AI_DEFAULT_DEEP_MODEL = "deepseek-v4-pro"
# 官方价格，元 / 百万 tokens：（输入·缓存命中, 输入·缓存未命中, 输出）。这是高峰价，空闲时段减半。
# 高峰 = 北京时间周一到周五 9–12 点、14–18 点（法定节假日算空闲，这里没法判断，所以费用只是估算）。
# 2026-12-04 查自 https://api-docs.deepseek.com/zh-cn/quick_start/pricing ，官方调价后改这里。
AI_PRICES = {"deepseek-flash": (0.04, 2.0, 8.0), "deepseek-v4-pro": (0.30, 9.0, 27.0)}
AI_ALIASES = {"deepseek-v4-flash": "deepseek-flash", "deepseek-v4-flash-vision-exp": "deepseek-flash"}
AI_TIMEOUT = 60
THINKING_TOKEN_ALLOWANCE = 8192
AI_TIMEOUT_DEEP = 180     # 汇总那一步输入长、输出也长，给宽一点
AI_ERRORS = {400: "请求格式不对", 401: "key 不对或者已经失效，到「设置」里重新填", 402: "DeepSeek 账户余额不足，先去充值",
             422: "请求参数不对（多半是模型名写错了）", 429: "请求太频繁，过一会儿再试", 500: "DeepSeek 服务器出错，过一会儿再试",
             503: "DeepSeek 服务器繁忙，过一会儿再试"}


def is_priced(model):
    return AI_ALIASES.get(model, model) in AI_PRICES


def ai_peak(ts):
    t = time.gmtime(ts + 8 * 3600)   # 北京时间
    return t.tm_wday < 5 and (9 <= t.tm_hour < 12 or 14 <= t.tm_hour < 18)


def ai_cost(model, usage, ts):
    """按官方价格估这次花了多少钱（元）。不认识的模型返回 None，界面上就只显示 tokens。"""
    price = AI_PRICES.get(AI_ALIASES.get(model, model))
    if not price:
        return None
    miss = max(0, usage["prompt"] - usage["cache"])
    yuan = (usage["cache"] * price[0] + miss * price[1] + usage["completion"] * price[2]) / 1_000_000
    return round(yuan * (1 if ai_peak(ts) else 0.5), 5)


class DeepSeek:
    def __init__(self, data_dir, settings, demo_key, report_error):
        self._data_dir = data_dir
        self._settings = settings
        self._demo_key = demo_key
        self._report_error = report_error
        self._secrets_lock = threading.Lock()

    def _secrets_path(self):
        return Path(self._data_dir()) / "secrets.json"


    def _secrets_load(self):
        try:
            with open(self._secrets_path(), encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}


    def set_key(self, key):
        """Save or clear the key without truncating the previous file during a failed write."""
        with self._secrets_lock:
            path = self._secrets_path()
            saved = self._secrets_load()
            if key:
                saved["deepseek_api_key"] = key
            else:
                saved.pop("deepseek_api_key", None)
            if not saved:
                path.unlink(missing_ok=True)
                return
            fd, temp_path = tempfile.mkstemp(prefix=".secrets-", suffix=".tmp", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(saved, file)
                os.chmod(temp_path, 0o600)
                os.replace(temp_path, path)
            finally:
                Path(temp_path).unlink(missing_ok=True)


    def key(self):
        """返回 (key, 来源)。先看「设置」里填的，再看环境变量。只在服务端内部用，绝不发给网页。"""
        demo_key = self._demo_key()
        if demo_key is not None:
            return demo_key, "demo"
        k = str(self._secrets_load().get("deepseek_api_key") or "").strip()
        if k:
            return k, "file"
        k = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        return (k, "env") if k else ("", None)


    def model(self, role="fast"):
        """fast：逐条提炼、评论区 AI 总结用；deep：汇总成报告那一步用。都在「设置」里能改。"""
        return self._settings()["model_deep" if role == "deep" else "model_fast"]


    def public_settings(self):
        """给网页看的设置状态：只说有没有、哪来的、末 4 位，不给 key 本身。"""
        k, src = self.key()
        m = self.model()
        return {"configured": bool(k), "source": src, "tail": k[-4:] if k else "", "model": m, "default_model": AI_DEFAULT_MODEL,
                "model_deep": self.model("deep"), "models": list(AI_PRICES), "priced": is_priced(m)}


    def _post(self, payload, key, timeout=AI_TIMEOUT):
        """唯一一处往 DeepSeek 发请求的地方。返回 (HTTP 状态码, 响应正文)；连不上或超时会抛异常。"""
        if self._demo_key() is not None:
            raise RuntimeError("演示模式不调 DeepSeek")
        req = urllib.request.Request(AI_URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(2_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(20000).decode("utf-8", "replace")


    def chat(self, messages, max_tokens, json_mode=True, role="fast", thinking=None):
        """调一次 DeepSeek（不重试）。成功返回 (结果, None)，失败返回 (None, 给用户看的中文提示)。
        role=fast 用普通对话模型、不开深度思考（省钱也快）；role=deep 是汇总那一步，模型和要不要深度思考都在设置里。"""
        if self._demo_key() is not None:
            return None, "演示模式：不会真的去调 DeepSeek"
        key, _src = self.key()
        if not key:
            return None, "还没设置 DeepSeek 的 key，先到「设置」里填"
        think = role == "deep" and (self._settings()["deep_thinking"] if thinking is None else thinking)
        limit = AI_TIMEOUT if role == "fast" else AI_TIMEOUT_DEEP
        # Thinking tokens and the JSON answer share the same completion allowance.
        payload = {"model": self.model(role), "messages": messages, "max_tokens": max_tokens + (THINKING_TOKEN_ALLOWANCE if think else 0), "stream": False,
                   "thinking": {"type": "enabled" if think else "disabled"}}
        if not think:
            payload["temperature"] = 0.3
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        t0 = time.time()
        try:
            status, text = self._post(payload, key, limit)
        except (socket.timeout, TimeoutError):
            return None, f"DeepSeek 超过 {limit} 秒没返回，这次没有结果，也没有自动重试"
        except Exception as e:  # noqa: BLE001
            reason = getattr(e, "reason", None)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                return None, f"DeepSeek 超过 {limit} 秒没返回，这次没有结果，也没有自动重试"
            return None, "连不上 DeepSeek（网络或代理的问题）：" + cut(str(reason or e).replace(key, "***"), 120)
        try:
            env = json.loads(text)
        except ValueError:
            env = {}
        if status != 200:
            err = env.get("error") if isinstance(env, dict) else None
            detail = cut(str((err.get("message") if isinstance(err, dict) else "") or "").replace(key, "***"), 140)
            msg = AI_ERRORS.get(status, f"DeepSeek 返回了错误（{status}）")
            self._report_error("AI 总结（DeepSeek）", f"{status} {detail}")
            return None, msg + (f"。对方说：{detail}" if detail and status not in (401, 402) else "")
        try:
            choice = env["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            return None, "DeepSeek 返回的格式看不懂，这次没有结果"
        u = env.get("usage")
        u = u if isinstance(u, dict) else {}
        hit = to_int(u.get("prompt_cache_hit_tokens"))
        if hit is None:
            details = u.get("prompt_tokens_details")
            hit = (to_int(details.get("cached_tokens")) or 0) if isinstance(details, dict) else 0
        usage = {"prompt": to_int(u.get("prompt_tokens")) or 0, "completion": to_int(u.get("completion_tokens")) or 0,
                 "cache": hit}
        return {"content": content, "finish": choice.get("finish_reason") or "", "usage": usage,
                "output_limit": payload["max_tokens"], "thinking": bool(think),
                "model": str(env.get("model") or payload["model"])[:60], "ms": int((time.time() - t0) * 1000)}, None
