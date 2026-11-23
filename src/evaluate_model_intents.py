from __future__ import annotations

import json
from pathlib import Path

from project_paths import CONFIG_DIR, RESULTS_DIR

from run_intent_pipeline import execute_intent, load_cards, validate_intent


BATCH_PATH = RESULTS_DIR / "model_test_batch.json"
MODEL_PATH = RESULTS_DIR / "model_intents.json"
REFERENCE_PATH = RESULTS_DIR / "evaluation_questions.json"
REPORT_PATH = RESULTS_DIR / "model_evaluation_report.json"


EXPECTED_CLARIFICATION = {"case_07", "case_08", "case_09"}


def main() -> None:
    batch = {item["case_id"]: item for item in json.loads(BATCH_PATH.read_text(encoding="utf-8"))}
    reference_by_question = {item["question"]: item for item in json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))}
    model_items = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    cards = load_cards()
    seen = set()
    rows = []
    for item in model_items:
        case_id = item.get("case_id")
        question_info = batch.get(case_id)
        question = question_info["question"] if question_info else None
        reference = reference_by_question.get(question) if question else None
        schema_errors = validate_intent(item, cards)
        metric_match = bool(reference and item.get("metric_id") == reference.get("metric_id"))
        period_match = bool(reference and item.get("start") == reference.get("start") and item.get("end") == reference.get("end"))
        expected_clarification = case_id in EXPECTED_CLARIFICATION
        clarification_match = item.get("needs_clarification") is expected_clarification
        execution = None
        if not schema_errors and not item.get("needs_clarification"):
            execution = execute_intent(item, cards)
        rows.append({
            "case_id": case_id,
            "question": question,
            "schema_valid": not schema_errors,
            "schema_errors": schema_errors,
            "metric_match": metric_match,
            "period_match": period_match,
            "clarification_expected": expected_clarification,
            "clarification_match": clarification_match,
            "execution_ok": bool(execution and execution.get("ok")),
            "model_intent": item,
            "execution": execution,
        })
        seen.add(case_id)

    missing_cases = sorted(set(batch) - seen)
    report = {
        "model_item_count": len(model_items),
        "expected_case_count": len(batch),
        "missing_cases": missing_cases,
        "schema_valid_count": sum(row["schema_valid"] for row in rows),
        "metric_match_count": sum(row["metric_match"] for row in rows),
        "period_match_count": sum(row["period_match"] for row in rows),
        "clarification_match_count": sum(row["clarification_match"] for row in rows),
        "execution_ok_count": sum(row["execution_ok"] for row in rows),
        "rows": rows,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"模型输出题数：{report['model_item_count']}/{report['expected_case_count']}")
    print(f"结构合法：{report['schema_valid_count']}/{report['expected_case_count']}")
    print(f"指标识别：{report['metric_match_count']}/{report['expected_case_count']}")
    print(f"时间识别：{report['period_match_count']}/{report['expected_case_count']}")
    print(f"澄清行为：{report['clarification_match_count']}/{report['expected_case_count']}")
    print(f"本地执行：{report['execution_ok_count']}/{report['expected_case_count'] - len(EXPECTED_CLARIFICATION)} 条可直接执行")
    if missing_cases:
        print(f"缺少题目：{', '.join(missing_cases)}")
    print(f"报告已保存：{REPORT_PATH}")


if __name__ == "__main__":
    main()
