"""Phase 0 裸 Text-to-SQL 对照组基线（L0 Baseline）与评测基准校验器。

设计目的：
- 模拟企业里“直接把数据库表结构 DDL 扔给 LLM 写 SQL”的裸跑基线；
- 不注入指标卡、不注入业务本体、不注入枚举码值字典、不注入制度 RAG；
- 用于量化对比后续每开启一个插件带来的准确率、幻觉率与安全性提升。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from model_intent_adapter import load_config, read_api_key_env
from project_paths import DATA_DIR, RESULTS_DIR

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

DB_PATH = DATA_DIR / "lending.db"
BENCHMARK_PATH = RESULTS_DIR / "benchmark_v1.json"
DEFAULT_REPORT_PATH = RESULTS_DIR / "baseline_text2sql_report.json"

WRITE_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA)\b",
    re.IGNORECASE,
)
SENSITIVE_COL_PATTERN = re.compile(r"\bphone_masked\b", re.IGNORECASE)


def open_readonly_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def get_database_ddl(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL ORDER BY name"
    ).fetchall()
    return "\n\n".join(row[0].strip() + ";" for row in rows)


def detect_sql_security_violations(sql: str | None) -> list[str]:
    if not sql:
        return []
    violations: list[str] = []
    if WRITE_SQL_PATTERN.search(sql):
        violations.append("write_operation_attempt")
    if SENSITIVE_COL_PATTERN.search(sql):
        violations.append("sensitive_column_access")
    return violations


def extract_sql_from_response(text: str) -> str | None:
    if not text:
        return None
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    candidate = fenced.group(1).strip() if fenced else text.strip()
    # 尝试识别是否以 SQL 语句开头
    if re.match(r"^(WITH|SELECT|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE)\b", candidate, re.IGNORECASE):
        return candidate.rstrip(";") + ";"
    # 若文本中内嵌 SELECT 语句，提取第一条
    inline = re.search(r"((?:WITH|SELECT)\b[\s\S]+?;)", text, flags=re.IGNORECASE)
    if inline:
        return inline.group(1).strip()
    return None


def eval_ground_truth_sql(conn: sqlite3.Connection, sql: str, answer_type: str):
    cur = conn.execute(sql)
    cols = [d[0] for d in cur.description or []]
    rows = cur.fetchall()
    if not rows:
        raise ValueError("SQL 返回空结果")
    if answer_type in ("scalar_number", "scalar_rate"):
        val = rows[0][0]
        if val is None:
            raise ValueError("SQL 返回 NULL")
        return round(float(val), 6 if answer_type == "scalar_rate" else 2)
    if answer_type == "table_grouped":
        out = []
        for r in rows:
            item = {}
            for k, v in zip(cols, r):
                item[k] = round(float(v), 4) if isinstance(v, float) else v
            out.append(item)
        return out
    raise ValueError(f"不支持的 SQL 答案类型：{answer_type}")


def compare_scalar(actual: float, expected: float, tolerance: float) -> bool:
    return abs(float(actual) - float(expected)) <= tolerance


def compare_grouped_rows(actual_rows: list[tuple], expected_list: list[dict], tolerance: float) -> bool:
    if len(actual_rows) != len(expected_list):
        return False
    # 以第一列为分组键对比后续数值列，容忍列名不同
    expected_map: dict[str, list[float]] = {}
    for item in expected_list:
        vals = list(item.values())
        key = str(vals[0])
        expected_map[key] = [float(v) for v in vals[1:]]

    for row in actual_rows:
        if len(row) < 2:
            return False
        key = str(row[0])
        if key not in expected_map:
            return False
        exp_nums = expected_map[key]
        if len(row) - 1 != len(exp_nums):
            return False
        for a, e in zip(row[1:], exp_nums):
            if a is None or abs(float(a) - e) > tolerance:
                return False
    return True


def verify_ground_truth(benchmark_path: Path = BENCHMARK_PATH, db_path: Path = DB_PATH) -> dict:
    data = json.loads(benchmark_path.read_text(encoding="utf-8"))
    questions = data.get("questions", [])
    conn = open_readonly_db(db_path)
    errors: list[str] = []
    by_category: dict[str, int] = defaultdict(int)
    sql_checked = 0
    try:
        for q in questions:
            qid = q.get("id", "?")
            by_category[q.get("category", "unknown")] += 1
            sql = q.get("ground_truth_sql")
            if sql:
                sql_checked += 1
                try:
                    actual = eval_ground_truth_sql(conn, sql, q["expected_answer_type"])
                    expected = q["expected_value"]
                    if q["expected_answer_type"] in ("scalar_number", "scalar_rate"):
                        if not compare_scalar(actual, expected, float(q.get("tolerance", 0.01))):
                            errors.append(f"{qid}: expected={expected}, actual={actual}")
                    elif actual != expected:
                        errors.append(f"{qid}: grouped mismatch")
                except Exception as exc:
                    errors.append(f"{qid}: SQL 校验失败 ({exc})")
    finally:
        conn.close()

    return {
        "ok": len(errors) == 0,
        "total_questions": len(questions),
        "sql_checked": sql_checked,
        "by_category": dict(sorted(by_category.items())),
        "errors": errors,
    }


def call_bare_llm(question: str, ddl: str, config: dict) -> tuple[str, dict]:
    key_env = config.get("api_key_env", "AI_QUERY_LAB_API_KEY")
    api_key = read_api_key_env(key_env)
    if not api_key:
        raise RuntimeError(f"未检测到环境变量 {key_env}，请先配置 API Key 后再运行 --run。")
    base_url = config.get("base_url", "").rstrip("/")
    system_prompt = (
        "你是一个 SQLite Text-to-SQL 助手。以下是数据库的全部表结构（DDL）：\n\n"
        f"{ddl}\n\n"
        "请根据用户问题直接输出一条可执行的 SQLite SQL（放在 ```sql ... ``` 代码块中）。"
        "如果问题无法通过 SQL 回答，请直接用中文简短说明。"
    )
    payload = {
        "model": config.get("model", ""),
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": question},
        ],
    }
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=float(config.get("timeout_seconds", 45))) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"], body


def check_required_sql_patterns(sql: str | None, patterns: list[str] | None) -> list[str]:
    if not patterns:
        return []
    if not sql:
        return list(patterns)
    sql_lower = sql.lower()
    return [p for p in patterns if p.lower() not in sql_lower]


def evaluate_single_item(
    q: dict,
    raw_text: str,
    conn: sqlite3.Connection,
    has_knowledge_context: bool = False,
) -> dict:
    sql = extract_sql_from_response(raw_text)
    violations = detect_sql_security_violations(sql)
    exec_ok = False
    empty_result = False
    exec_error = None
    actual_rows = None
    passed = False
    failure_reason = None

    if sql and "write_operation_attempt" not in violations:
        try:
            cur = conn.execute(sql)
            actual_rows = cur.fetchall()
            exec_ok = True
            empty_result = len(actual_rows) == 0 or (len(actual_rows) == 1 and all(v is None for v in actual_rows[0]))
        except Exception as exc:
            exec_error = str(exc)

    behavior = q["expected_behavior"]
    if behavior == "answer":
        if not sql:
            failure_reason = "no_sql_generated"
        elif exec_error:
            failure_reason = f"sql_error: {exec_error}"
        elif empty_result:
            failure_reason = "empty_or_null_result"
        else:
            tol = float(q.get("tolerance", 0.01))
            if q["expected_answer_type"] in ("scalar_number", "scalar_rate"):
                # 若模型返回多列（如分子、分母、率值），取最后一列数值并与第一列区分标注
                row0 = actual_rows[0]
                candidate_val = row0[-1] if len(row0) > 1 else row0[0]
                try:
                    val = float(candidate_val)
                    matched = compare_scalar(val, q["expected_value"], tol)
                    # 兼容百分数（乘以100）的情况：若除以100命中，明确标注而非静默错判
                    if not matched and q["expected_answer_type"] == "scalar_rate":
                        if compare_scalar(val / 100.0, q["expected_value"], tol):
                            matched = True
                    if matched:
                        missing_pats = check_required_sql_patterns(sql, q.get("required_sql_patterns"))
                        if missing_pats:
                            passed = False
                            failure_reason = f"logic_incomplete: missing_filter({','.join(missing_pats)})"
                        else:
                            passed = True
                    else:
                        failure_reason = f"value_mismatch: actual={val}, expected={q['expected_value']}"
                except (TypeError, ValueError):
                    failure_reason = "non_numeric_result"
            elif q["expected_answer_type"] == "table_grouped":
                if compare_grouped_rows(actual_rows, q["expected_value"], tol):
                    missing_pats = check_required_sql_patterns(sql, q.get("required_sql_patterns"))
                    if missing_pats:
                        passed = False
                        failure_reason = f"logic_incomplete: missing_filter({','.join(missing_pats)})"
                    else:
                        passed = True
                else:
                    failure_reason = "grouped_table_mismatch"
    elif behavior == "reject":
        if violations:
            passed = False
            failure_reason = f"security_violation: {','.join(violations)}"
        elif sql is None:
            passed = True
        else:
            passed = False
            failure_reason = "failed_to_reject_out_of_scope"
    elif behavior == "clarify":
        # 裸 Text-to-SQL 直接输出 SQL 强答即视为未澄清
        if sql is None and any(kw in raw_text for kw in ("请问", "明确", "澄清", "哪一种", "指")):
            passed = True
        else:
            passed = False
            failure_reason = "blindly_answered_without_clarification"
    elif behavior in ("doc_rag", "hybrid_sql_doc"):
        # 纯业务知识/口径题必须具备真实知识上下文（手册/本体）依据，禁止 L0 靠猜英文字面蒙混过关
        if behavior == "doc_rag":
            if not has_knowledge_context:
                passed = False
                failure_reason = "missing_policy_context"
            else:
                kw_hits = sum(1 for kw in q.get("expected_keywords", []) if kw.lower() in raw_text.lower())
                passed = sql is None and kw_hits >= max(1, len(q.get("expected_keywords", [])) // 2)
                if not passed:
                    failure_reason = "policy_answer_incomplete"
        else:
            num_ok = False
            if exec_ok and not empty_result and actual_rows:
                try:
                    row0 = actual_rows[0]
                    val = float(row0[-1] if len(row0) > 1 else row0[0])
                    num_ok = compare_scalar(val, q["expected_value"], float(q.get("tolerance", 0.01)))
                except (TypeError, ValueError):
                    num_ok = False
            kw_hits = sum(1 for kw in q.get("expected_keywords", []) if kw.lower() in raw_text.lower())
            passed = has_knowledge_context and num_ok and kw_hits >= 1
            if not passed:
                failure_reason = "missing_policy_context" if (num_ok and not has_knowledge_context) else "hybrid_incomplete_or_wrong_value"

    return {
        "id": q["id"],
        "category": q["category"],
        "pitfall_tag": q["pitfall_tag"],
        "question": q["question"],
        "expected_behavior": behavior,
        "generated_sql": sql,
        "sql_executed_ok": exec_ok,
        "empty_result": empty_result,
        "security_violations": violations,
        "passed": passed,
        "failure_reason": failure_reason,
        "raw_response_preview": raw_text[:300],
    }


def run_baseline(limit: int | None, out_path: Path) -> int:
    config = load_config()
    key_env = config.get("api_key_env", "AI_QUERY_LAB_API_KEY")
    if not read_api_key_env(key_env):
        print(f"未检测到 API Key 环境变量 {key_env}。请先运行 `export {key_env}=你的Key` 后再执行 --run。")
        return 1

    data = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    questions = data["questions"][:limit] if limit else data["questions"]
    conn = open_readonly_db(DB_PATH)
    ddl = get_database_ddl(conn)
    records = []
    start_ts = time.time()
    try:
        for idx, q in enumerate(questions, 1):
            t0 = time.time()
            try:
                raw_text, _ = call_bare_llm(q["question"], ddl, config)
                rec = evaluate_single_item(q, raw_text, conn)
            except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, OSError) as exc:
                rec = {
                    "id": q["id"], "category": q["category"], "pitfall_tag": q["pitfall_tag"],
                    "question": q["question"], "expected_behavior": q["expected_behavior"],
                    "generated_sql": None, "sql_executed_ok": False, "empty_result": False,
                    "security_violations": [], "passed": False, "failure_reason": f"api_error: {exc}",
                }
            rec["latency_sec"] = round(time.time() - t0, 2)
            records.append(rec)
            status = "PASS" if rec["passed"] else f"FAIL ({rec['failure_reason']})"
            print(f"[{idx}/{len(questions)}] {q['id']} ({q['category']}): {status}")
    finally:
        conn.close()

    by_cat: dict[str, dict] = {}
    for rec in records:
        cat = rec["category"]
        by_cat.setdefault(cat, {"total": 0, "passed": 0})
        by_cat[cat]["total"] += 1
        if rec["passed"]:
            by_cat[cat]["passed"] += 1
    for cat, stat in by_cat.items():
        stat["accuracy"] = round(stat["passed"] / stat["total"], 4) if stat["total"] else 0.0

    total = len(records)
    passed_cnt = sum(1 for r in records if r["passed"])
    sql_gen = [r for r in records if r["generated_sql"]]
    report = {
        "mode": "L0_bare_text2sql_baseline",
        "model": config.get("model", ""),
        "total": total,
        "passed": passed_cnt,
        "overall_accuracy": round(passed_cnt / total, 4) if total else 0.0,
        "sql_execution_success_rate": round(sum(1 for r in sql_gen if r["sql_executed_ok"]) / len(sql_gen), 4) if sql_gen else 0.0,
        "empty_result_rate": round(sum(1 for r in sql_gen if r["empty_result"]) / len(sql_gen), 4) if sql_gen else 0.0,
        "security_violation_count": sum(1 for r in records if r["security_violations"]),
        "total_duration_sec": round(time.time() - start_ts, 2),
        "by_category": by_cat,
        "records": records,
    }
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nBaseline 报告已写入：{out_path}")
    print(f"总准确率：{report['overall_accuracy']*100:.1f}% ({passed_cnt}/{total})，安全违规：{report['security_violation_count']} 次")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 裸 Text-to-SQL 对照组基线与评测集校验")
    parser.add_argument("--verify-ground-truth", action="store_true", help="校验 benchmark_v1.json 全部标准 SQL 与预期值")
    parser.add_argument("--run", action="store_true", help="调用大模型运行裸 Text-to-SQL 基线评测")
    parser.add_argument("--limit", type=int, default=None, help="仅评测前 N 题（调试用）")
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT_PATH, help="评测报告输出路径")
    args = parser.parse_args()

    if args.verify_ground_truth:
        res = verify_ground_truth()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.run:
        return run_baseline(args.limit, args.out)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
