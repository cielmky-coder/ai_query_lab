from __future__ import annotations

import json
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from project_paths import CONFIG_DIR, RESULTS_DIR, WEB_DIR
from run_intent_pipeline import build_rule_intent, execute_intent
from query_semantic_layer import neighbors, search as search_semantic_layer
from query_vector_store import retrieve as retrieve_vector_store
from agent_workflow import run_workflow
from model_intent_adapter import config_status, run_model_intent


CATALOG_PATH = CONFIG_DIR / "metric_cards.json"
REPORT_PATH = RESULTS_DIR / "evaluation_report.json"
MODEL_REPORT_PATH = RESULTS_DIR / "model_evaluation_report.json"
GRAPH_PATH = CONFIG_DIR / "metadata_graph.json"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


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
        if path not in ["/api/workflow", "/api/model-intent"]:
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 65536:
                raise ValueError("请求内容长度不合适。")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求必须是 JSON 对象。")
            if path == "/api/model-intent":
                return self.send_json(run_model_intent(payload.get("question", ""), payload.get("as_of", "2025-07-15")))
            return self.send_json(run_workflow(payload.get("question", ""), payload.get("intent")))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return self.send_json({"ok": False, "stage": "input", "message": str(exc), "steps": []}, 400)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    print("借贷 AI 问数实验台已启动：http://127.0.0.1:8765")
    print("按 Ctrl+C 停止")
    try:
        webbrowser.open("http://127.0.0.1:8765")
    except Exception as exc:
        print(f"浏览器自动打开失败，请手动访问 http://127.0.0.1:8765：{exc}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
