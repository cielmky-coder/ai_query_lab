from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

from query_metrics import DB_PATH, run_metrics, format_value
from project_paths import CONFIG_DIR


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


LEGACY_ALIASES = {
    "credit_application_count": ["授信申请数", "授信申请量", "授信申请", "申请授信"],
    "credit_approval_rate": ["授信通过率", "授信审批通过率", "批核通过率", "审批通过率", "过件率", "核准率"],
    "avg_approved_amount": ["平均授信额度", "平均额度", "平均批核额度", "户均授信额度", "平均获批金额", "平均授信通过额度", "平均审批通过额度"],
    "loan_application_count": ["借款申请数", "借款申请量", "借款申请", "申请借款", "发起借款", "支用申请量", "用信申请量", "用信申请"],
    "loan_conversion_rate": ["借款转化率", "授信转借款", "借款转化"],
    "disbursed_amount": ["放款金额", "放款总金额", "放款总额", "累计放款", "下款金额"],
    "repayment_completion_rate": ["还款完成率", "还款率", "还款达成率", "按时结清率", "还款履约", "结清率", "按期还清"],
    "overdue_rate": ["逾期率", "逾期比例", "逾期情况", "逾期客户占比", "欠款逾期率", "逾期占比"],
    "overdue_principal": ["逾期本金", "逾期金额", "逾期本金余额", "逾期欠款本金", "逾期未还本金"],
}


def load_semantic_aliases() -> dict[str, list[str]]:
    """以指标语义层为主，保留旧别名作为兼容兜底。"""
    try:
        semantics_path = CONFIG_DIR / "semantic_layer.json"
        cards_path = CONFIG_DIR / "metric_cards.json"
        semantics = json.loads(semantics_path.read_text(encoding="utf-8"))
        cards = json.loads(cards_path.read_text(encoding="utf-8"))
        card_names = {item["metric_id"]: item["name"] for item in cards}
        aliases = {}
        for item in semantics["metrics"]:
            values = list(item.get("aliases", []))
            if item["metric_id"] in card_names:
                values.append(card_names[item["metric_id"]])
            values.extend(LEGACY_ALIASES.get(item["metric_id"], []))
            aliases[item["metric_id"]] = sorted(set(values), key=len, reverse=True)
        return aliases
    except (OSError, json.JSONDecodeError, KeyError):
        return LEGACY_ALIASES


ALIASES = load_semantic_aliases()


def detect_metric(question: str) -> str | None:
    if "授信" in question and any(word in question for word in ["通过", "批准", "核准", "过件"]):
        if any(word in question for word in ["平均", "户均", "额度", "金额"]):
            return "avg_approved_amount"
        return "credit_approval_rate"
    if any(word in question for word in ["授信到", "授信后", "支用转化", "支用的转化", "借款转化", "借款行为的用户占比"]):
        return "loan_conversion_rate"
    if any(word in question for word in ["放款", "下款"]) and any(word in question for word in ["金额", "总额", "规模"]):
        return "disbursed_amount"
    if any(word in question for word in ["还款", "结清", "履约", "按期还清"]):
        if any(word in question for word in ["完成率", "还款率", "结清率", "履约", "比例", "按期", "按时"]):
            return "repayment_completion_rate"
    if "逾期" in question:
        if any(word in question for word in ["本金", "欠款金额", "欠款本金"]):
            return "overdue_principal"
        return "overdue_rate"
    if "overdue" in question.lower() and "本金" in question:
        return "overdue_principal"
    matches = []
    for metric_id, aliases in ALIASES.items():
        for alias in aliases:
            if alias in question:
                matches.append((len(alias), metric_id))
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def detect_period(question: str) -> tuple[str, str]:
    year_match = re.search(r"(20\d{2})年", question)
    year = int(year_match.group(1)) if year_match else 2025
    if "上半年" in question:
        return f"{year:04d}-01-01", f"{year:04d}-06-30"
    if "下半年" in question:
        return f"{year:04d}-07-01", f"{year:04d}-12-31"
    quarter_match = re.search(r"第([一二三四1-4])季度", question)
    if quarter_match:
        quarter_text = quarter_match.group(1)
        quarter = {"一": 1, "二": 2, "三": 3, "四": 4}.get(quarter_text, int(quarter_text) if quarter_text.isdigit() else 1)
        start_month = (quarter - 1) * 3 + 1
        start = date(year, start_month, 1)
        if quarter == 4:
            next_quarter = date(year + 1, 1, 1)
        else:
            next_quarter = date(year, start_month + 3, 1)
        return start.isoformat(), (next_quarter - timedelta(days=1)).isoformat()
    month_match = re.search(r"(\d{1,2})月", question)
    if month_match:
        month = int(month_match.group(1))
        if month == 12:
            next_month = f"{year + 1:04d}-01-01"
        else:
            next_month = f"{year:04d}-{month + 1:02d}-01"
        end = date.fromisoformat(next_month) - timedelta(days=1)
        return f"{year:04d}-{month:02d}-01", end.isoformat()
    return f"{year:04d}-01-01", f"{year:04d}-12-31"


def detect_filters(question: str, metric_id: str | None = None) -> list[dict]:
    """只识别白名单维度和值，绝不把自然语言直接拼进 SQL。"""
    filters = []
    channel_aliases = {
        "app": ["app渠道", "APP渠道", "应用渠道"],
        "organic": ["自然渠道", "自然流量"],
        "partner": ["合作渠道", "合作方渠道"],
        "telemarketing": ["电销渠道", "电话营销渠道"],
    }
    for value, aliases in channel_aliases.items():
        if any(alias in question for alias in aliases):
            filters.append({"field": "channel", "operator": "=", "value": value})
            break

    risk_match = re.search(r"(?:风险(?:等级|级别)?|评级)\s*([ABCD])\s*(?:级|类)?|([ABCD])\s*(?:级风险|风险等级|风险级别)", question, re.IGNORECASE)
    if risk_match:
        grade = risk_match.group(1) or risk_match.group(2)
        filters.append({"field": "risk_grade", "operator": "=", "value": grade.upper()})

    city_aliases = {
        "first": ["一线城市", "一线地区"],
        "second": ["二线城市", "二线地区"],
        "third": ["三线城市", "三线地区"],
        "other": ["其他城市", "其他地区"],
    }
    for value, aliases in city_aliases.items():
        if any(alias in question for alias in aliases):
            filters.append({"field": "city", "operator": "=", "value": value})
            break

    term_match = re.search(r"(3|6|9|12)\s*(?:个月|期)", question)
    if term_match:
        filters.append({"field": "term_months", "operator": "=", "value": int(term_match.group(1))})

    if any(term in question for term in ["已放款", "已下款", "实际放款"]):
        filters.append({"field": "loan_status", "operator": "=", "value": "disbursed"})
    elif any(term in question for term in ["借款已审批", "借款已通过"]):
        filters.append({"field": "loan_status", "operator": "=", "value": "approved"})
    elif any(term in question for term in ["借款被拒", "借款拒绝"]):
        filters.append({"field": "loan_status", "operator": "=", "value": "rejected"})

    return filters


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a simple Chinese metric matcher")
    parser.add_argument("question")
    parser.add_argument("--as-of", default="2025-07-15")
    args = parser.parse_args()
    metric_id = detect_metric(args.question)
    if not metric_id:
        print("未识别到指标。当前支持：" + "、".join(alias[0] for alias in ALIASES.values()))
        raise SystemExit(2)
    start, end = detect_period(args.question)
    conn = sqlite3.connect(DB_PATH)
    try:
        results = run_metrics(conn, start, end, args.as_of)
    finally:
        conn.close()
    row = next(item for item in results if item["metric_id"] == metric_id)
    print(f"识别指标：{row['name']}")
    print(f"统计期间：{start} 至 {end}")
    print(f"结果：{format_value(row['value'], row['unit'])}")
    print("说明：当前版本使用固定指标口径和本地 SQLite 查询，尚未接入模型。")


if __name__ == "__main__":
    main()
