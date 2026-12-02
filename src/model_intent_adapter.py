from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

if os.name == "nt":
    import winreg

from project_paths import CONFIG_DIR, PROJECT_ROOT
from run_intent_pipeline import build_rule_intent, execute_intent, load_cards, validate_intent


CONFIG_PATH = CONFIG_DIR / "model_provider.json"
EXAMPLE_CONFIG_PATH = CONFIG_DIR / "model_provider.example.json"
SCHEMA_PATH = CONFIG_DIR / "intent_schema.json"
SEMANTICS_PATH = CONFIG_DIR / "semantic_layer.json"
DOTENV_PATH = PROJECT_ROOT / ".env"


def _read_dotenv_value(name: str) -> str | None:
    if not DOTENV_PATH.exists():
        return None
    for raw_line in DOTENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == name:
            val = v.strip().strip('"').strip("'")
            if val and not val.startswith("请把") and not val.startswith("YOUR_"):
                return val
    return None


def read_api_key_env(name: str) -> str | None:
    """读取当前进程变量；未设置时自动读取项目根目录 .env，Windows 下兼容用户级变量。"""
    value = os.environ.get(name)
    if value:
        return value
    dotenv_value = _read_dotenv_value(name)
    if dotenv_value:
        return dotenv_value
    if os.name == "nt":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value, _ = winreg.QueryValueEx(key, name)
                return str(value) if value else None
        except (FileNotFoundError, OSError):
            return None
    return None


def load_config() -> dict:
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_CONFIG_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def config_status() -> dict:
    config = load_config()
    provider = config.get("provider", "")
    key_env = config.get("api_key_env", "AI_QUERY_LAB_API_KEY")
    env_name_valid = bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env))
    return {
        "provider": provider,
        "model": config.get("model", ""),
        "configured_file": CONFIG_PATH.exists(),
        "api_key_ready": bool(read_api_key_env(key_env)) if provider != "mock" and env_name_valid else provider == "mock",
        "api_key_env": key_env if env_name_valid else "<配置错误：这里应填写环境变量名>",
        "api_key_env_valid": env_name_valid,
        "is_mock": provider == "mock",
    }


def build_system_prompt() -> str:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    semantics = json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))
    metrics = [{"metric_id": item["metric_id"], "aliases": item["aliases"], "dimensions": item["dimensions"]} for item in semantics["metrics"]]
    return (
        "你是借贷业务问数系统的意图解析器。只输出一个 JSON 对象，不要 Markdown，不要解释。"
        "必须符合给定 schema；不能生成 SQL，不能猜测没有提供的筛选值；存在统计粒度歧义时 needs_clarification 必须为 true。\n"
        f"schema={json.dumps(schema, ensure_ascii=False)}\n"
        f"metric_semantics={json.dumps(metrics, ensure_ascii=False)}"
    )


def parse_json(text: str) -> dict:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            raise ValueError("模型没有返回可解析的 JSON。")
        value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("模型返回的 JSON 必须是对象。")
    return value


def call_openai_compatible(question: str, config: dict) -> tuple[str, dict]:
    key_env = config.get("api_key_env", "AI_QUERY_LAB_API_KEY")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
        raise RuntimeError("model_provider.json 的 api_key_env 应填写环境变量名，不要填写 API Key 本身。")
    api_key = read_api_key_env(key_env)
    if not api_key:
        raise RuntimeError(f"没有找到 API Key 环境变量：{key_env}")
    base_url = config.get("base_url", "").rstrip("/")
    if not base_url:
        raise RuntimeError("模型配置缺少 base_url。")
    payload = {
        "model": config.get("model", ""),
        "temperature": 0,
        "messages": [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": question},
        ],
    }
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=float(config.get("timeout_seconds", 45))) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"模型接口连接失败：{exc.reason}") from exc
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("模型接口响应中没有 choices[0].message.content。") from exc
    return content, body


def propose_intent(question: str, as_of: str = "2025-07-15") -> dict:
    config = load_config()
    if config.get("provider") == "mock":
        return {"provider": "mock", "model": config.get("model"), "raw_text": json.dumps(build_rule_intent(question, as_of), ensure_ascii=False), "intent": build_rule_intent(question, as_of), "usage": None}
    raw_text, raw_response = call_openai_compatible(question, config)
    intent = parse_json(raw_text)
    if intent.get("as_of") is None:
        intent["as_of"] = as_of
    # 不需要澄清时，部分模型会返回 null；归一化为空字符串以符合意图协议。
    if intent.get("clarification_question") is None and intent.get("needs_clarification") is False:
        intent["clarification_question"] = ""
    return {"provider": config.get("provider"), "model": config.get("model"), "raw_text": raw_text, "intent": intent, "usage": raw_response.get("usage")}


def run_model_intent(question: str, as_of: str = "2025-07-15") -> dict:
    try:
        proposal = propose_intent(question, as_of)
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "stage": "model", "message": str(exc), "config": config_status()}
    cards = load_cards()
    intent = proposal["intent"]
    # 本地语义层是硬闸门：模型漏掉粒度歧义时，不能直接执行。
    local_guard = build_rule_intent(question, as_of)
    guardrail = []
    if local_guard.get("needs_clarification") and not intent.get("needs_clarification"):
        intent["needs_clarification"] = True
        intent["clarification_question"] = local_guard["clarification_question"]
        guardrail.append("本地语义层拦截了模型漏判的澄清场景")
    proposal["intent"] = intent
    errors = validate_intent(intent, cards)
    if errors:
        return {"ok": False, "stage": "validation", "message": "；".join(errors), "proposal": proposal, "guardrail": guardrail, "config": config_status()}
    execution = execute_intent(intent, cards)
    return {"ok": execution["ok"], "stage": execution["stage"], "proposal": proposal, "execution": execution, "guardrail": guardrail, "config": config_status()}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    args = parser.parse_args()
    print(json.dumps(run_model_intent(args.question), ensure_ascii=False, indent=2))
