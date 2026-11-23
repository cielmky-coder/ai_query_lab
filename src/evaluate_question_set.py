from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

from project_paths import CONFIG_DIR, RESULTS_DIR

from ask_metrics import detect_metric, detect_period
from query_metrics import DB_PATH, run_metrics


QUESTION_PATH = RESULTS_DIR / "evaluation_questions.json"
REPORT_PATH = RESULTS_DIR / "evaluation_report.json"


def semantic_warnings(question: str, metric_id: str) -> list[str]:
    warnings = []
    if metric_id == "avg_approved_amount" and "户均" in question:
        warnings.append("户均通常按去重用户计算，当前指标按授信申请记录计算")
    if metric_id == "repayment_completion_rate" and ("按时" in question or "履约" in question):
        warnings.append("按时结清率通常需要区分逾期后还清，当前指标只计算 paid 期数占比")
    if metric_id == "overdue_rate" and "客户" in question:
        warnings.append("客户占比是用户粒度，当前逾期率按还款计划期数计算")
    return warnings


def main() -> None:
    questions = json.loads(QUESTION_PATH.read_text(encoding="utf-8"))
    results = []
    metric_counts = Counter()
    for index, item in enumerate(questions, start=1):
        question = item.get("question", "")
        expected_metric = item.get("metric_id")
        actual_metric = detect_metric(question)
        expected_period = (item.get("start"), item.get("end"))
        actual_period = detect_period(question)
        metric_counts[expected_metric] += 1
        warnings = semantic_warnings(question, expected_metric)
        if actual_period[1] < "2025-01-01" or actual_period[0] > "2025-06-30":
            warnings.append("问题时间超出当前模拟数据范围，属于空数据边界题")
        result = {
            "index": index,
            "question": question,
            "expected_metric": expected_metric,
            "actual_metric": actual_metric,
            "metric_match": actual_metric == expected_metric,
            "expected_period": list(expected_period),
            "actual_period": list(actual_period),
            "period_match": tuple(expected_period) == actual_period,
            "warnings": warnings,
        }
        results.append(result)

    with sqlite3.connect(DB_PATH) as conn:
        for item in results:
            if item["metric_match"] and item["period_match"]:
                values = run_metrics(conn, item["expected_period"][0], item["expected_period"][1], "2025-07-15")
                row = next(v for v in values if v["metric_id"] == item["expected_metric"])
                item["value"] = row["value"]
                item["unit"] = row["unit"]

    report = {
        "question_count": len(results),
        "metric_counts": dict(metric_counts),
        "metric_match_count": sum(item["metric_match"] for item in results),
        "period_match_count": sum(item["period_match"] for item in results),
        "fully_match_count": sum(item["metric_match"] and item["period_match"] for item in results),
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"题目数：{len(results)}")
    print(f"指标覆盖：{dict(metric_counts)}")
    print(f"指标匹配：{report['metric_match_count']}/{len(results)}")
    print(f"时间识别：{report['period_match_count']}/{len(results)}")
    print(f"完整匹配：{report['fully_match_count']}/{len(results)}")
    print(f"评测报告：{REPORT_PATH}")
    print("待检查项：")
    for item in results:
        if item["warnings"] or not item["metric_match"] or not item["period_match"]:
            print(f"- {item['index']}. {item['question']}")
            for warning in item["warnings"]:
                print(f"  · {warning}")
            if not item["metric_match"]:
                print(f"  · 指标识别为 {item['actual_metric']}，期望为 {item['expected_metric']}")
            if not item["period_match"]:
                print(f"  · 时间识别为 {item['actual_period']}，期望为 {item['expected_period']}")


if __name__ == "__main__":
    main()
