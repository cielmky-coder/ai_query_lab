from __future__ import annotations

import argparse
import json
import sqlite3
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import fields
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from project_paths import CONFIG_DIR, DATA_DIR, RESULTS_DIR, WEB_DIR
from pipeline_engine import PluginConfig, run_query
from plugins.ontology_obda import load_ontology_context
from run_intent_pipeline import build_rule_intent, execute_intent
from query_semantic_layer import neighbors, search as search_semantic_layer
from query_vector_store import retrieve as retrieve_vector_store
from agent_workflow import run_workflow
from model_intent_adapter import config_status, run_model_intent
from validate_ontology import SHAPES_PATH, read_ontology, validate_all


CATALOG_PATH = CONFIG_DIR / "metric_cards.json"
REPORT_PATH = RESULTS_DIR / "evaluation_report.json"
MODEL_REPORT_PATH = RESULTS_DIR / "model_evaluation_report.json"
GRAPH_PATH = CONFIG_DIR / "metadata_graph.json"
MAX_BODY_BYTES = 65536
SENSITIVE_PLACEHOLDER = "[敏感列-防火墙受控]"
TABLE_NAMES = {
    "user": "用户", "credit_application": "授信申请",
    "loan_application": "借款申请", "repayment_plan": "还款计划",
}
# SQLite DDL 不含业务注释；以下说明对应 docs/data_spec.md 的字段口径。
COLUMN_COMMENTS = {
    "user_id": "用户唯一标识", "register_time": "用户注册时间",
    "gender": "性别：male 男、female 女、unknown 未知", "age": "年龄（岁）",
    "city_level": "城市等级：first 一线、second 二线、third 三线、other 其他",
    "region": "大区：east_china 华东、north_china 华北、south_china 华南、west_china 华西",
    "risk_level": "注册初始风险分层：A、B、C、D",
    "phone_masked": "模拟脱敏手机号；敏感列，受 SQL 防火墙控制",
    "credit_apply_id": "授信申请唯一标识（借款表中为关联授信）",
    "product_type": "产品：cash_loan 现金贷、installment 分期消费、credit_line 循环额度",
    "apply_time": "申请时间", "apply_amount": "申请授信额度（元）",
    "approved_amount": "审批通过额度（元）；拒绝时为 0",
    "credit_status": "授信状态：approved 通过、rejected 拒绝、pending 待审批",
    "risk_grade": "审批风险等级：A、B、C、D", "reject_reason": "拒绝原因；通过时为空",
    "decision_time": "审批决策时间", "loan_apply_id": "借款申请唯一标识（还款表中为关联借款）",
    "loan_amount": "申请借款金额（元）", "term_months": "借款期限（月）：3、6、9、12",
    "annual_interest_rate": "年化利率；例如 0.18 表示 18%",
    "loan_status": "借款状态：approved 通过、rejected 拒绝、cancelled 取消、disbursed 已放款",
    "disbursement_time": "实际放款时间；未放款时为空",
    "disbursed_amount": "实际放款本金（元）；不含服务费，未放款为 0",
    "service_fee": "放款服务费（元）；仅已放款时有值", "repayment_id": "还款计划唯一标识",
    "installment_no": "还款期数，从 1 开始", "due_date": "应还日期",
    "principal_due": "应还本金（元）", "interest_due": "应还利息（元）",
    "total_due": "应还总额（元）", "paid_date": "实际还款日期；未还为空",
    "paid_principal": "已还本金（元）", "paid_interest": "已还利息（元）",
    "repayment_status": "还款状态：paid 已还、unpaid 未还、overdue 逾期",
    "overdue_days": "逾期天数；未逾期为 0",
}
DIMENSION_NAMES = {
    "region": "用户大区", "city_level": "城市等级", "register_channel": "用户注册渠道",
    "risk_level": "注册风险分层", "product_type": "产品类型", "channel": "当前动作渠道",
    "action_channel": "当前动作渠道", "credit_channel": "授信动作渠道", "risk_grade": "授信风险等级",
}
PLUGIN_SLOTS = [
    {"id": "metric_layer", "layer": "L1", "name": "指标语义层", "status": "ready",
     "description": "锁定指标口径、枚举与时间角色，解决同名渠道混淆和分母算错。"},
    {"id": "ontology_obda", "layer": "L2", "name": "本体 OBDA", "status": "ready",
     "description": "将业务对象与表关系映射为虚拟知识图谱，解决跨表关联与 1:N 扇出重复计算。"},
    {"id": "hybrid_rag", "layer": "L3", "name": "混合 RAG", "status": "coming_soon",
     "description": "联合检索结构化数据与制度手册，解决有数字却缺业务规则依据的问题。"},
    {"id": "guardrails", "layer": "L4", "name": "护栏与防火墙", "status": "coming_soon",
     "description": "扩展权限、语义校验与风险解释；当前基础只读和敏感列拦截始终生效。"},
    {"id": "agent_orchestrator", "layer": "L5", "name": "Agent 编排", "status": "coming_soon",
     "description": "拆解多步问题、选择工具并复核结果，解决单次查询难以完成的复杂任务。"},
]


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def lab_assets() -> dict:
    tables, relations = [], []
    # 仅选择非敏感字段，用字面占位符替代敏感列；不把手机号读入 Python。
    with closing(sqlite3.connect((DATA_DIR / "lending.db").as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        for table, name in TABLE_NAMES.items():
            columns = []
            for column in conn.execute(f'PRAGMA table_info("{table}")'):
                comment = COLUMN_COMMENTS.get(column["name"], "业务字段")
                if column["name"] == "channel":
                    comment = {"user": "用户注册渠道：organic 自然流量、app 应用、partner 合作方、telemarketing 电销",
                               "credit_application": "授信动作渠道：app 应用、h5 网页、mini_program 小程序、partner_api 合作方接口",
                               "loan_application": "借款动作渠道：app 应用、h5 网页、mini_program 小程序、partner_api 合作方接口"}[table]
                columns.append({"name": column["name"], "type": column["type"], "comment": comment,
                                "sensitive": column["name"] == "phone_masked", "primary_key": bool(column["pk"])})
            projection = ", ".join("? AS phone_masked" if c["sensitive"] else f'"{c["name"]}"' for c in columns)
            params = [SENSITIVE_PLACEHOLDER] if any(c["sensitive"] for c in columns) else []
            samples = [dict(row) for row in conn.execute(f'SELECT {projection} FROM "{table}" ORDER BY rowid LIMIT 5', params)]
            ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
            tables.append({"table_name": table, "name": name, "ddl": ddl,
                           "row_count": conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0],
                           "columns": columns, "sample_rows": samples})
            for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")'):
                relations.append({"from_table": fk["table"], "from_column": fk["to"],
                                  "to_table": table, "to_column": fk["from"], "cardinality": "1:N"})
        ontology_assets = read_ontology()
        shapes_turtle = SHAPES_PATH.read_text(encoding="utf-8")
        ontology = {
            **load_ontology_context(assets=ontology_assets),
            "turtle_source": ontology_assets[2],
            "shapes_source": shapes_turtle,
            "validation": validate_all(conn, assets=ontology_assets, shapes_source=shapes_turtle),
        }
    registry = load_json(CONFIG_DIR / "metric_registry.json")
    metrics = []
    for metric in registry["metrics"]:
        item = dict(metric)
        item["allowed_dimensions"] = {
            key: {"column": column, "name": DIMENSION_NAMES.get(key, key),
                  "enums": registry["enums"].get(registry.get("dimension_enums", {}).get(key, key), {})}
            for key, column in metric["allowed_dimensions"].items()
        }
        metrics.append(item)
    status = config_status()
    # 白名单输出就绪状态；不返回配置文件、环境变量内容或 API Key。
    model_status = {key: status.get(key) for key in ("provider", "model", "api_key_ready", "is_mock", "configured_file")}
    return {"l0_schema": {"tables": tables, "relations": relations}, "l1_metrics": metrics, "l2_ontology": ontology,
            "plugin_slots": PLUGIN_SLOTS, "model_status": model_status}


def lab_eval_overview() -> dict:
    history = load_json(RESULTS_DIR / "eval_history.json")
    benchmark = load_json(RESULTS_DIR / "benchmark_v1.json")
    reports, missing = {}, []
    for key, filename in (("round0", "baseline_text2sql_report.json"),
                          ("l0", "baseline_text2sql_report_v2.json"),
                          ("l1", "phase1_metric_layer_report.json")):
        path = RESULTS_DIR / filename
        reports[key] = load_json(path) if path.exists() else None
        if reports[key] is None:
            missing.append(filename)
    phase2_path = RESULTS_DIR / "phase2_l1_l2_report.json"
    reports["l2"] = load_json(phase2_path) if phase2_path.exists() else None
    rounds = list(history["rounds"])
    if reports["l2"] is not None:
        report = reports["l2"]
        if not any(Path(item.get("report_file", "")).name == phase2_path.name for item in rounds):
            rounds.append({
                "round_id": "Round 2 (L1 + L2)",
                "report_file": str(phase2_path.relative_to(RESULTS_DIR.parent)),
                "total": report["total"], "passed": report["passed"],
                "overall_accuracy": report["overall_accuracy"], "by_category": report["by_category"],
                "l1_hit_rate": report.get("l1_hit_rate"), "l2_hit_rate": report.get("l2_hit_rate"),
                "delta_summary": "在指标层未命中时尝试本体 OBDA，支持跨表查询与扇出控制。",
                "changes_from_prev": "启用 L2 后，路由依次尝试 L1、L2、L0。",
                "core_summary": "逐题结果保留实际路由、SQL 与本体引用。",
            })
    indexes = {key: {record["id"]: record for record in (report or {}).get("records", [])}
               for key, report in reports.items()}
    questions = [{**question, "l0": indexes["l0"].get(question["id"]),
                  "l1": indexes["l1"].get(question["id"]), "l2": indexes["l2"].get(question["id"])}
                 for question in benchmark["questions"]]
    return {"rounds": rounds, "benchmark": benchmark, "reports": reports,
            "questions": questions, "missing_reports": missing,
            "comparison_note": "历史 L0 为 45 题，当前基准与 L1 为 46 题；未出现在报告中的题目显示为未评测。各轮按原始分母展示，复判含评分与快照修订，不等同于纯插件增益。"}


def parse_plugins(value) -> PluginConfig:
    names = {field.name for field in fields(PluginConfig)}
    if isinstance(value, list):
        if not all(isinstance(name, str) and name in names for name in value):
            raise ValueError("插件列表包含未知槽位。")
        value = dict.fromkeys(value, True)
    if not isinstance(value, dict) or any(name not in names for name in value):
        raise ValueError("plugins 必须是插件名列表或开关对象。")
    if any(type(enabled) is not bool for enabled in value.values()):
        raise ValueError("插件开关必须为布尔值。")
    ready = {slot["id"] for slot in PLUGIN_SLOTS if slot["status"] == "ready"}
    if any(enabled and name not in ready for name, enabled in value.items()):
        raise ValueError("该插件尚待解锁，当前支持 metric_layer 和 ontology_obda。")
    return PluginConfig(**value)


def validate_lab_question(payload: dict) -> tuple[str, str]:
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError("question 必须是 1–4000 字的非空文本。")
    as_of = payload.get("as_of", "2025-07-15")
    if not isinstance(as_of, str) or len(as_of) != 10:
        raise ValueError("as_of 必须为 YYYY-MM-DD 日期。")
    try:
        if date.fromisoformat(as_of).isoformat() != as_of:
            raise ValueError("非标准日期格式")
    except ValueError:
        raise ValueError("as_of 必须为有效的 YYYY-MM-DD 日期。") from None
    return question.strip(), as_of


def get_catalog_item(metric_id: str):
    return next((item for item in load_json(CATALOG_PATH) if item["metric_id"] == metric_id), None)


def warnings_for(question: str, start: str, end: str, metric_id: str) -> list[str]:
    warnings = []
    if metric_id == "avg_approved_amount" and "户均" in question:
        warnings.append("“户均”通常是用户粒度，当前指标按授信申请记录计算。")
    if metric_id == "repayment_completion_rate" and any(word in question for word in ["按时", "履约"]):
        warnings.append("“按时结清率”与“还款完成率”不完全相同，当前指标只判断是否为 paid。")
    if metric_id == "overdue_rate" and "客户" in question:
        warnings.append("“客户占比”是用户粒度，当前逾期率按还款计划期数计算。")
    if end < "2025-01-01" or start > "2025-06-30":
        warnings.append("问题时间超出当前模拟数据范围，结果可能为 0；这是数据边界提示。")
    return warnings


def ask(question: str, as_of: str = "2025-07-15") -> dict:
    cards = load_json(CATALOG_PATH)
    card_map = {item["metric_id"]: item for item in cards}
    retrieval = retrieve_vector_store(question)
    intent = build_rule_intent(question, as_of)
    pipeline_result = execute_intent(intent, card_map)
    if not pipeline_result["ok"] and pipeline_result["stage"] == "clarification":
        return {
            "ok": False,
            "stage": "clarification",
            "error": pipeline_result["message"],
            "intent": pipeline_result["intent"],
            "retrieved_knowledge": retrieval["matches"][:3],
        }
    if not pipeline_result["ok"]:
        return {"ok": False, "error": pipeline_result.get("message") or "问题暂时无法执行。", "stage": pipeline_result.get("stage")}
    intent = pipeline_result["intent"]
    value = pipeline_result["result"]
    definition = pipeline_result["metric_card"]
    metric_id = intent["metric_id"]
    start, end = intent["start"], intent["end"]
    return {
        "ok": True,
        "question": question,
        "metric_id": metric_id,
        "metric_name": value["name"],
        "start": start,
        "end": end,
        "as_of": as_of,
        "value": value["value"],
        "unit": value["unit"],
        "definition": definition,
        "warnings": warnings_for(question, start, end, metric_id),
        "filters": intent.get("filters", []),
        "retrieved_knowledge": retrieval["matches"][:3],
        "trace": [
            "检索本地 RAG 知识片段",
            "检查指标语义层的统计对象、时间角色和可用维度",
            f"识别指标：{value['name']}",
            f"解析时间：{start} 至 {end}",
            f"解析筛选条件：{len(intent.get('filters', []))} 个",
            "根据语义层澄清规则检查是否存在粒度歧义",
            "加载指标卡中的统计粒度和口径",
            "调用本地 SQLite 固定查询",
            "返回结果并检查口径风险",
        ],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/api/lab/assets", "/api/lab/eval-overview"):
            try:
                return self.send_json(lab_assets() if parsed.path.endswith("/assets") else lab_eval_overview())
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, SyntaxError):
                return self.send_json({"ok": False, "message": "本地资产或评测文件读取失败，请检查文件完整性。"}, 500)
        if parsed.path == "/api/catalog":
            return self.send_json(load_json(CATALOG_PATH))
        if parsed.path == "/api/evaluation":
            return self.send_json(load_json(REPORT_PATH))
        if parsed.path == "/api/model-evaluation":
            return self.send_json(load_json(MODEL_REPORT_PATH))
        if parsed.path == "/api/model-status":
            return self.send_json(config_status())
        if parsed.path == "/api/semantic":
            params = parse_qs(parsed.query)
            query = params.get("query", [""])[0]
            graph = load_json(GRAPH_PATH)
            matches = search_semantic_layer(query) if query.strip() else []
            for item in matches:
                item["relations"] = neighbors(item["node"]["id"])
            return self.send_json({"query": query, "node_count": len(graph["nodes"]), "edge_count": len(graph["edges"]), "matches": matches})
        if parsed.path == "/api/rag":
            params = parse_qs(parsed.query)
            query = params.get("query", [""])[0]
            return self.send_json(retrieve_vector_store(query) if query.strip() else {"query": query, "matches": []})
        if parsed.path == "/api/ask":
            params = parse_qs(parsed.query)
            question = params.get("question", [""])[0]
            as_of = params.get("as_of", ["2025-07-15"])[0]
            return self.send_json(ask(question, as_of))
        if parsed.path in ["/", "/index.html"]:
            content = (WEB_DIR / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        self.send_error(404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ["/api/workflow", "/api/model-intent", "/api/lab/query", "/api/lab/compare"]:
            return self.send_error(404)
        try:
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("请求必须使用 Content-Length。")
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > MAX_BODY_BYTES:
                raise ValueError("请求内容长度不合适。")
            def reject_constant(_value):
                raise ValueError("请求包含非法 JSON 数值。")
            payload = json.loads(self.rfile.read(length).decode("utf-8"), parse_constant=reject_constant)
            if not isinstance(payload, dict):
                raise ValueError("请求必须是 JSON 对象。")
            if path.startswith("/api/lab/"):
                question, as_of = validate_lab_question(payload)
                if path.endswith("/query"):
                    plugins = parse_plugins(payload.get("plugins", {}))
                else:
                    left_plugins = parse_plugins(payload.get("left_plugins", {}))
                    right_plugins = parse_plugins(payload.get("right_plugins", {"metric_layer": True}))
                try:
                    if path.endswith("/query"):
                        result = run_query(question, plugins, as_of)
                    else:
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            left = pool.submit(run_query, question, left_plugins, as_of)
                            right = pool.submit(run_query, question, right_plugins, as_of)
                            result = {"question": question, "left": left.result(), "right": right.result()}
                    return self.send_json(result)
                except Exception:
                    # 模型/网络异常细节可能含凭据，HTTP 响应只提供固定错误信息。
                    return self.send_json({"ok": False, "message": "问数执行失败，请检查本地模型配置与服务状态。"}, 500)
            if path == "/api/model-intent":
                return self.send_json(run_model_intent(payload.get("question", ""), payload.get("as_of", "2025-07-15")))
            return self.send_json(run_workflow(payload.get("question", ""), payload.get("intent")))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return self.send_json({"ok": False, "stage": "input", "message": "请求无效：请检查 JSON、请求长度、非空 question、插件开关及日期。", "steps": []}, 400)


def main(argv=None):
    parser = argparse.ArgumentParser(description="借贷 AI 问数 · DataAgent 插件化消融实验台")
    parser.add_argument("--port", type=int, default=8765, help="本地监听端口（默认 8765；0 表示临时端口）")
    parser.add_argument("--no-browser", action="store_true", help="禁用自动打开浏览器")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port 必须在 0–65535 之间")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"借贷 AI 问数实验台已启动：{url}", flush=True)
    print("按 Ctrl+C 停止")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            print(f"浏览器自动打开失败，请手动访问 {url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
