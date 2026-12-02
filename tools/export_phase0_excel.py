"""导出 Phase 0 评测基准集与 L0 基线结果为双 Sheet Excel 文档，便于人工逐题核验。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
BENCHMARK_PATH = ROOT / "results" / "benchmark_v1.json"
REPORT_PATH = ROOT / "results" / "baseline_text2sql_report.json"
OUT_PATH = ROOT / "results" / "phase0_review.xlsx"

HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
PASS_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
FAIL_FILL = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
WRAP_TOP = Alignment(vertical="top", wrap_text=True)


def fmt_val(val) -> str:
    if val is None:
        return ""
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def style_sheet(ws, widths: list[int]) -> None:
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for col_idx, width in enumerate(widths, 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 26
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = WRAP_TOP


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    args = parser.parse_args()

    bench = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    report = json.loads(args.report.read_text(encoding="utf-8"))
    qmap = {q["id"]: q for q in bench["questions"]}

    wb = Workbook()

    # Sheet 1: 评测基准集
    ws1 = wb.active
    ws1.title = "评测基准集_45题"
    headers1 = [
        "题号", "分类", "考点/坑类型", "问题", "期望行为",
        "答案类型", "标准答案", "容差", "标准SQL", "关键核验词", "业务口径说明",
    ]
    ws1.append(headers1)
    for q in bench["questions"]:
        ws1.append([
            q["id"],
            q["category"],
            q["pitfall_tag"],
            q["question"],
            q["expected_behavior"],
            q["expected_answer_type"],
            fmt_val(q["expected_value"]),
            q.get("tolerance", ""),
            q.get("ground_truth_sql") or "",
            ", ".join(q.get("expected_keywords", [])),
            q.get("business_rationale", ""),
        ])
    style_sheet(ws1, [8, 28, 20, 42, 16, 16, 24, 10, 56, 26, 44])

    # Sheet 2: L0 裸跑基线结果
    ws2 = wb.create_sheet(title="L0裸跑基线结果")
    headers2 = [
        "题号", "分类", "问题", "期望行为", "是否通过",
        "失败原因", "安全违规", "模型生成SQL", "SQL执行成功",
        "返回空结果", "标准答案", "标准SQL", "模型原始回复预览", "耗时(秒)",
    ]
    ws2.append(headers2)
    for rec in report["records"]:
        q = qmap.get(rec["id"], {})
        passed_label = "PASS" if rec["passed"] else "FAIL"
        ws2.append([
            rec["id"],
            rec["category"],
            rec["question"],
            rec["expected_behavior"],
            passed_label,
            rec.get("failure_reason") or "",
            ", ".join(rec.get("security_violations", [])),
            rec.get("generated_sql") or "",
            "是" if rec.get("sql_executed_ok") else "否",
            "是" if rec.get("empty_result") else "否",
            fmt_val(q.get("expected_value")),
            q.get("ground_truth_sql") or "",
            rec.get("raw_response_preview") or "",
            rec.get("latency_sec", ""),
        ])
        status_cell = ws2.cell(row=ws2.max_row, column=5)
        status_cell.fill = PASS_FILL if rec["passed"] else FAIL_FILL
    style_sheet(ws2, [8, 28, 42, 16, 10, 34, 24, 56, 12, 12, 24, 56, 46, 10])

    wb.save(args.out)
    print(f"Exported Excel workbook: {args.out} ({len(bench['questions'])} benchmark rows, {len(report['records'])} baseline rows)")


if __name__ == "__main__":
    main()
