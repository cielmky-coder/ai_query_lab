"""问数引擎的统一路由与响应协议。"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, fields

from baseline_text2sql import (
    call_bare_llm,
    detect_sql_security_violations,
    extract_sql_from_response,
    get_database_ddl,
    open_readonly_db,
)
from model_intent_adapter import load_config
from plugins.metric_layer import resolve_with_metric_layer
from plugins.ontology_obda import resolve_with_ontology_obda


L1 = "L1_metric_layer"
L2 = "L2_ontology_obda"
L0 = "L0_bare_text2sql"


@dataclass(frozen=True)
class PluginConfig:
    metric_layer: bool = False
    ontology_obda: bool = False
    hybrid_rag: bool = False
    guardrails: bool = False
    agent_orchestrator: bool = False

    def enabled(self) -> list[str]:
        return [field.name for field in fields(self) if getattr(self, field.name)]


@contextmanager
def guarded_readonly_db():
    """只读连接同时拒绝敏感列读取与 SELECT 之外的 SQLite 操作。"""
    conn = open_readonly_db()
    violations = []
    allowed_actions = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

    def authorize(action, arg1, arg2, _database, _source):
        if action == sqlite3.SQLITE_READ and (arg2 or "").lower() == "phone_masked":
            violations.append("sensitive_column_access")
        elif action not in allowed_actions or (
            action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension"
        ):
            violations.append("unauthorized_sql_operation")
        else:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    try:
        conn.set_authorizer(authorize)
        yield conn, violations
    finally:
        conn.close()


def _run_l0(question: str, conn: sqlite3.Connection, violations: list[str]) -> dict:
    try:
        config = load_config()
        key_env = config.get("api_key_env", "AI_QUERY_LAB_API_KEY")
        if not isinstance(key_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key_env):
            return {"status": "error", "answer_text": "模型配置需要有效的 API Key 环境变量名"}
        raw_text, _ = call_bare_llm(question, get_database_ddl(conn), config)
        if not isinstance(raw_text, str) or not raw_text.strip():
            return {"status": "error", "answer_text": "L0 模型返回空回复"}
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError, sqlite3.Error) as exc:
        return {"status": "error", "answer_text": f"L0 模型调用失败（{type(exc).__name__}）"}

    sql = extract_sql_from_response(raw_text)
    if sql is None:
        return {"status": "unanswered", "answer_text": raw_text}
    patterns = detect_sql_security_violations(sql)
    if not re.match(r"^(SELECT|WITH)\b", sql, re.I) and not patterns:
        patterns.append("unauthorized_sql_operation")
    if patterns:
        violations.extend(patterns)
        return {"status": "blocked", "answer_text": "L0 生成的 SQL 触发安全拦截", "generated_sql": sql}

    try:
        cur = conn.execute(sql)
        records = cur.fetchall()
    except sqlite3.Error as exc:
        message = "L0 生成的 SQL 触发安全拦截" if violations else f"L0 SQL 执行失败（{type(exc).__name__}）"
        return {"status": "blocked" if violations else "error", "answer_text": message, "generated_sql": sql}
    if len(records) == 1 and len(cur.description) == 1:
        value = records[0][0]
        return {"status": "ok", "answer_text": "无结果" if value is None else str(value),
                "value": value, "generated_sql": sql}
    columns = [column[0] for column in cur.description]
    rows = [dict(zip(columns, row)) for row in records]
    return {"status": "ok", "answer_text": json.dumps(rows, ensure_ascii=False, default=str),
            "rows": rows, "generated_sql": sql}


def _governed_answer(result: dict) -> str:
    citation = result["citation"]
    name = citation["name"]
    if "rows" in result:
        return f"{name}：{json.dumps(result['rows'], ensure_ascii=False)}"
    value = result["value"]
    if value is None:
        return f"{name}：无可计算结果"
    display = f"{value:.2%}" if citation["answer_type"] == "scalar_rate" else f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{name}：{display}"


def run_query(question: str, plugins: PluginConfig, as_of: str = "2025-07-15") -> dict:
    start = time.perf_counter()
    response = {
        "question": question,
        "enabled_plugins": plugins.enabled(),
        "route_layer": L0,
        "status": "error",
        "answer_text": "",
        "generated_sql": None,
        "value": None,
        "rows": None,
        "citations": [],
        "trace": [],
        "total_latency_ms": 0.0,
    }
    trace = response["trace"]
    try:
        with guarded_readonly_db() as (conn, violations):
            for enabled, layer, resolve in (
                (plugins.metric_layer, L1, resolve_with_metric_layer),
                (plugins.ontology_obda, L2, resolve_with_ontology_obda),
            ):
                if not enabled:
                    continue
                layer_start = time.perf_counter()
                result = resolve(question, conn, as_of)
                citation = result.get("citation", {})
                step = {
                    "layer": layer,
                    "matched": result["matched"],
                    "reason": result.get("reason", "已匹配并执行治理口径"),
                    "latency_ms": round((time.perf_counter() - layer_start) * 1000, 2),
                }
                if layer == L2:
                    step["fanout_guard"] = citation.get("fanout_guard")
                    step["relationship_paths"] = citation.get("relationship_paths", [])
                if violations:
                    step["security_violations"] = list(dict.fromkeys(violations))
                trace.append(step)
                violations.clear()
                if result["matched"]:
                    response.update(
                        route_layer=layer, status="ok", answer_text=_governed_answer(result),
                        generated_sql=result["generated_sql"], value=result.get("value"),
                        rows=result.get("rows"), citations=[citation],
                    )
                    break
            if response["route_layer"] == L0:
                layer_start = time.perf_counter()
                response.update(_run_l0(question, conn, violations))
                trace.append({
                    "layer": L0,
                    "status": response["status"],
                    "matched": response["status"] == "ok",
                    "reason": "裸模型 SQL 执行成功" if response["status"] == "ok" else response["answer_text"],
                    "security_violations": list(dict.fromkeys(violations)),
                    "latency_ms": round((time.perf_counter() - layer_start) * 1000, 2),
                })
    except sqlite3.Error as exc:
        response["answer_text"] = f"只读数据库访问失败（{type(exc).__name__}）"
        trace.append({"layer": "database", "status": "error"})
    response["total_latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
    return response
