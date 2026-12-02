from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

from project_paths import CONFIG_DIR, PROJECT_ROOT, RESULTS_DIR


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


ROOT = PROJECT_ROOT
DB_PATH = ROOT / "data" / "lending.db"
CATALOG_PATH = CONFIG_DIR / "metric_catalog.json"


def end_exclusive(end_date: str) -> str:
    return (date.fromisoformat(end_date) + timedelta(days=1)).isoformat()


def scalar(conn: sqlite3.Connection, sql: str, params: tuple) -> float:
    value = conn.execute(sql, params).fetchone()[0]
    return float(value or 0)


def filter_sql(filters: list[dict] | None, columns: dict[str, str]) -> tuple[str, list]:
    """把经过意图校验的筛选条件转换成白名单 SQL 片段。"""
    clauses = []
    params = []
    for item in filters or []:
        field = item.get("field")
        operator = item.get("operator", "=")
        value = item.get("value")
        if field not in columns:
            # run_metrics 一次计算全部指标；不属于当前指标所需数据表的字段跳过，
            # 最终指标是否允许该维度由意图语义层校验。
            continue
        if operator == "=":
            clauses.append(f"{columns[field]} = ?")
            params.append(value)
        elif operator == "in" and isinstance(value, list) and value:
            placeholders = ", ".join("?" for _ in value)
            clauses.append(f"{columns[field]} IN ({placeholders})")
            params.extend(value)
        else:
            raise ValueError(f"不支持的筛选条件：{field} {operator}")
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


def run_metrics(conn: sqlite3.Connection, start: str, end: str, as_of: str, filters: list[dict] | None = None) -> list[dict]:
    end_next = end_exclusive(end)
    results = []

    credit_columns = {
        "user_id": "ca.user_id", "channel": "ca.channel", "register_channel": "u.channel",
        "city": "u.city_level", "region": "u.region", "product_type": "ca.product_type",
        "risk_grade": "ca.risk_grade", "credit_status": "ca.credit_status",
    }
    loan_columns = {
        "user_id": "la.user_id", "channel": "la.channel", "register_channel": "u.channel",
        "credit_channel": "ca.channel", "city": "u.city_level", "region": "u.region",
        "product_type": "la.product_type", "risk_grade": "ca.risk_grade",
        "term_months": "la.term_months", "loan_status": "la.loan_status",
    }
    repayment_columns = {
        "user_id": "la.user_id", "channel": "la.channel", "register_channel": "u.channel",
        "city": "u.city_level", "region": "u.region", "product_type": "la.product_type",
        "term_months": "la.term_months", "repayment_status": "rp.repayment_status",
        "overdue_days": "rp.overdue_days",
    }
    credit_filter, credit_params = filter_sql(filters, credit_columns)
    loan_filter, loan_params = filter_sql(filters, loan_columns)
    repayment_filter, repayment_params = filter_sql(filters, repayment_columns)

    credit_from = "credit_application ca JOIN user u ON ca.user_id = u.user_id"
    loan_from = "loan_application la JOIN user u ON la.user_id = u.user_id LEFT JOIN credit_application ca ON la.credit_apply_id = ca.credit_apply_id"
    repayment_from = "repayment_plan rp JOIN loan_application la ON rp.loan_apply_id = la.loan_apply_id JOIN user u ON la.user_id = u.user_id"

    credit_count = scalar(conn, f"SELECT COUNT(*) FROM {credit_from} WHERE ca.apply_time >= ? AND ca.apply_time < ?{credit_filter}", (start, end_next, *credit_params))
    completed_credit_count = scalar(conn, f"SELECT COUNT(*) FROM {credit_from} WHERE ca.apply_time >= ? AND ca.apply_time < ? AND ca.credit_status IN ('approved', 'rejected'){credit_filter}", (start, end_next, *credit_params))
    approved_credit_count = scalar(conn, f"SELECT COUNT(*) FROM {credit_from} WHERE ca.apply_time >= ? AND ca.apply_time < ? AND ca.credit_status = 'approved'{credit_filter}", (start, end_next, *credit_params))
    avg_approved_amount = scalar(conn, f"SELECT AVG(ca.approved_amount) FROM {credit_from} WHERE ca.decision_time >= ? AND ca.decision_time < ? AND ca.credit_status = 'approved'{credit_filter}", (start, end_next, *credit_params))
    loan_count = scalar(conn, f"SELECT COUNT(*) FROM {loan_from} WHERE la.apply_time >= ? AND la.apply_time < ?{loan_filter}", (start, end_next, *loan_params))
    loan_users = scalar(conn, f"SELECT COUNT(DISTINCT la.user_id) FROM {loan_from} WHERE la.apply_time >= ? AND la.apply_time < ?{loan_filter}", (start, end_next, *loan_params))
    approved_users = scalar(conn, f"SELECT COUNT(DISTINCT ca.user_id) FROM {credit_from} WHERE ca.apply_time >= ? AND ca.apply_time < ? AND ca.credit_status = 'approved'{credit_filter}", (start, end_next, *credit_params))
    disbursed_amount = scalar(conn, f"SELECT SUM(la.disbursed_amount) FROM {loan_from} WHERE la.loan_status = 'disbursed' AND la.disbursement_time >= ? AND la.disbursement_time < ?{loan_filter}", (start, end_next, *loan_params))
    due_count = scalar(conn, f"SELECT COUNT(*) FROM {repayment_from} WHERE rp.due_date <= ?{repayment_filter}", (as_of, *repayment_params))
    paid_count = scalar(conn, f"SELECT COUNT(*) FROM {repayment_from} WHERE rp.due_date <= ? AND rp.repayment_status = 'paid'{repayment_filter}", (as_of, *repayment_params))
    overdue_count = scalar(conn, f"SELECT COUNT(*) FROM {repayment_from} WHERE rp.due_date <= ? AND rp.repayment_status = 'overdue'{repayment_filter}", (as_of, *repayment_params))
    overdue_principal = scalar(conn, f"SELECT SUM(rp.principal_due) FROM {repayment_from} WHERE rp.due_date <= ? AND rp.repayment_status = 'overdue'{repayment_filter}", (as_of, *repayment_params))

    results.extend([
        {"metric_id": "credit_application_count", "name": "授信申请数", "value": int(credit_count), "unit": "笔"},
        {"metric_id": "credit_approval_rate", "name": "授信通过率", "value": approved_credit_count / completed_credit_count if completed_credit_count else 0, "unit": "%"},
        {"metric_id": "avg_approved_amount", "name": "平均授信额度", "value": avg_approved_amount, "unit": "元"},
        {"metric_id": "loan_application_count", "name": "借款申请数", "value": int(loan_count), "unit": "笔"},
        {"metric_id": "loan_conversion_rate", "name": "借款转化率", "value": loan_users / approved_users if approved_users else 0, "unit": "%"},
        {"metric_id": "disbursed_amount", "name": "放款金额", "value": disbursed_amount, "unit": "元"},
        {"metric_id": "repayment_completion_rate", "name": "还款完成率", "value": paid_count / due_count if due_count else 0, "unit": "%"},
        {"metric_id": "overdue_rate", "name": "逾期率", "value": overdue_count / due_count if due_count else 0, "unit": "%"},
        {"metric_id": "overdue_principal", "name": "逾期本金", "value": overdue_principal, "unit": "元"},
    ])
    return results


def format_value(value: float, unit: str) -> str:
    if unit == "%":
        return f"{value * 100:.2f}%"
    if unit == "元":
        return f"{value:,.2f} 元"
    return f"{value:,} {unit}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run fixed lending metrics")
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2025-06-30")
    parser.add_argument("--as-of", default="2025-07-15")
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise SystemExit("lending.db not found; run build_lending_db.py first")
    with DB_PATH.open("rb"):
        pass
    conn = sqlite3.connect(DB_PATH)
    try:
        results = run_metrics(conn, args.start, args.end, args.as_of)
        print(f"统计期间：{args.start} 至 {args.end}")
        print(f"还款观察日：{args.as_of}")
        print("=" * 52)
        for row in results:
            print(f"{row['name']:<12} {format_value(row['value'], row['unit'])}")
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        output = RESULTS_DIR / "metric_results.json"
        output.write_text(json.dumps({"start": args.start, "end": args.end, "as_of": args.as_of, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已保存：{output}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
