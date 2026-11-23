from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import date
from pathlib import Path

from project_paths import CONFIG_DIR, PROJECT_ROOT, RESULTS_DIR

from ask_metrics import detect_filters, detect_metric, detect_period
from query_metrics import DB_PATH, run_metrics, format_value


ROOT = PROJECT_ROOT
CARDS_PATH = CONFIG_DIR / "metric_cards.json"
SCHEMA_PATH = CONFIG_DIR / "intent_schema.json"
SEMANTICS_PATH = CONFIG_DIR / "semantic_layer.json"
OUTPUT_PATH = RESULTS_DIR / "intent_result.json"


def load_cards() -> dict:
    return {item["metric_id"]: item for item in json.loads(CARDS_PATH.read_text(encoding="utf-8"))}


def load_semantics() -> dict:
    return {item["metric_id"]: item for item in json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))["metrics"]}


def build_rule_intent(question: str, as_of: str) -> dict:
    metric_id = detect_metric(question)
    start, end = detect_period(question)
    filters = detect_filters(question, metric_id)
    warnings = []
    needs_clarification = metric_id is None
    clarification_question = ""
    if metric_id is None:
        clarification_question = "你想查询哪个指标？"
    if metric_id == "avg_approved_amount" and "户均" in question:
        needs_clarification = True
        clarification_question = "你说的“户均授信额度”是按去重用户计算，还是按授信申请记录计算？"
    if metric_id == "overdue_rate" and "客户" in question:
        needs_clarification = True
        clarification_question = "你要看逾期还款计划期数占比，还是发生逾期的用户占比？"
    if metric_id == "repayment_completion_rate" and any(word in question for word in ["按时", "履约"]):
        needs_clarification = True
        clarification_question = "你要看已还期数占比，还是严格按应还日期前完成的按时还款率？"
    return {
        "metric_id": metric_id,
        "start": start,
        "end": end,
        "as_of": as_of,
        "filters": filters,
        "needs_clarification": needs_clarification,
        "clarification_question": clarification_question,
    }


def validate_intent(intent: dict, cards: dict) -> list[str]:
    if not isinstance(intent, dict):
        return ["意图必须是 JSON 对象"]
    errors = []
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    required = schema["required"]
    for field in required:
        if field not in intent:
            errors.append(f"缺少字段：{field}")
    if errors:
        return errors
    metric_id = intent.get("metric_id")
    if metric_id is not None and (not isinstance(metric_id, str) or metric_id not in cards):
        errors.append(f"不支持的指标：{metric_id}")
    if metric_id is None and not intent.get("needs_clarification"):
        errors.append("未识别指标时必须先澄清")
    if not isinstance(intent.get("needs_clarification"), bool):
        errors.append("needs_clarification 必须为布尔值")
    if not isinstance(intent.get("clarification_question"), str):
        errors.append("clarification_question 必须是文字")
    elif intent.get("needs_clarification") and not intent["clarification_question"].strip():
        errors.append("需要澄清时必须提供问题")
    semantic_map = load_semantics()
    allowed_dimensions = set(semantic_map.get(metric_id, {}).get("dimensions", []))
    for field in ["start", "end", "as_of"]:
        try:
            date.fromisoformat(intent.get(field, ""))
        except (ValueError, TypeError):
            errors.append(f"日期格式错误：{field}")
    if isinstance(intent.get("start"), str) and isinstance(intent.get("end"), str) and intent["start"] > intent["end"]:
        errors.append("开始日期晚于结束日期")
    filters = intent.get("filters")
    if not isinstance(filters, list):
        errors.append("filters 必须是数组")
        return errors
    dimensions = {item["dimension_id"]: item for item in json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))["dimensions"]}
    for item in filters:
        if not isinstance(item, dict):
            errors.append("每个筛选条件必须是对象")
            continue
        field = item.get("field")
        operator = item.get("operator")
        value = item.get("value")
        if field not in schema["filters"]["allowed_fields"] or field not in dimensions:
            errors.append(f"不允许的筛选字段：{field}")
            continue
        if operator not in schema["filters"]["allowed_operators"]:
            errors.append(f"不允许的筛选操作符：{operator}")
            continue
        if field not in allowed_dimensions:
            errors.append(f"指标 {metric_id} 不支持按 {field} 筛选")
        values = value if operator == "in" else [value]
        if not isinstance(values, list) or not values or len(values) > 20:
            errors.append(f"筛选值格式错误：{field}")
            continue
        allowed_values = dimensions[field].get("values")
        if field == "channel":
            allowed_values = ["organic", "app", "partner", "telemarketing"]
        elif field == "city":
            allowed_values = ["first", "second", "third", "other"]
        elif field == "risk_grade":
            allowed_values = ["A", "B", "C", "D"]
        elif field == "term_months":
            allowed_values = [3, 6, 9, 12]
        if allowed_values and any(v not in allowed_values for v in values):
            errors.append(f"筛选值不在允许范围：{field}")
        if any(not isinstance(v, (str, int, float)) or isinstance(v, bool) for v in values):
            errors.append(f"筛选值类型错误：{field}")
    return errors


def execute_intent(intent: dict, cards: dict) -> dict:
    errors = validate_intent(intent, cards)
    if errors:
        return {"ok": False, "stage": "validation", "errors": errors, "intent": intent}
    if intent["needs_clarification"]:
        return {
            "ok": False,
            "stage": "clarification",
            "message": intent["clarification_question"],
            "intent": intent,
        }
    try:
        with sqlite3.connect(DB_PATH) as conn:
            results = run_metrics(conn, intent["start"], intent["end"], intent["as_of"], intent.get("filters", []))
    except ValueError as exc:
        return {"ok": False, "stage": "validation", "errors": [str(exc)], "intent": intent}
    result = next(item for item in results if item["metric_id"] == intent["metric_id"])
    return {
        "ok": True,
        "stage": "completed",
        "intent": intent,
        "metric_card": cards[intent["metric_id"]],
        "result": result,
        "display_value": format_value(result["value"], result["unit"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the intent contract and local query engine")
    parser.add_argument("--question")
    parser.add_argument("--intent-json")
    parser.add_argument("--as-of", default="2025-07-15")
    args = parser.parse_args()
    if not args.question and not args.intent_json:
        raise SystemExit("请提供 --question 或 --intent-json")
    cards = load_cards()
    if args.intent_json:
        intent = json.loads(Path(args.intent_json).read_text(encoding="utf-8"))
    else:
        intent = build_rule_intent(args.question, args.as_of)
    result = execute_intent(intent, cards)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"结果已保存：{OUTPUT_PATH}")


if __name__ == "__main__":
    main()
