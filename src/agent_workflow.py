"""可观察的本地工具编排；意图可由规则或外部模型提供。"""
from __future__ import annotations

import json

from query_vector_store import retrieve
from run_intent_pipeline import build_rule_intent, execute_intent, load_cards, validate_intent


def run_workflow(question: str, proposed_intent: dict | None = None) -> dict:
    if not isinstance(question, str) or not question.strip():
        return {"ok": False, "stage": "input", "message": "请输入问题。", "steps": []}
    question = question.strip()
    steps = []
    hits = retrieve(question, top_k=3)["matches"]
    steps.append({"tool": "retrieve_knowledge", "status": "completed", "output": [
        {"id": hit["document"]["document_id"], "title": hit["document"]["title"],
         "score": hit["score"], "source": hit["document"]["source"]} for hit in hits
    ]})

    source = "external_model" if proposed_intent is not None else "local_rules"
    intent = proposed_intent if proposed_intent is not None else build_rule_intent(question, "2025-07-15")
    steps.append({"tool": "propose_intent", "source": source, "status": "completed", "output": intent})
    if not isinstance(intent, dict):
        steps.append({"tool": "validate_intent", "status": "rejected", "output": ["意图必须是 JSON 对象"]})
        return {"ok": False, "stage": "validation", "message": "意图必须是 JSON 对象。", "steps": steps}

    cards = load_cards()
    errors = validate_intent(intent, cards)
    steps.append({"tool": "validate_intent", "status": "rejected" if errors else "completed",
                  "output": errors if errors else {"metric_id": intent["metric_id"], "filters": intent["filters"]}})
    if errors:
        return {"ok": False, "stage": "validation", "message": "；".join(errors), "steps": steps}
    if intent["needs_clarification"]:
        steps.append({"tool": "request_clarification", "status": "waiting", "output": intent["clarification_question"]})
        return {"ok": False, "stage": "clarification", "message": intent["clarification_question"], "steps": steps}

    # 检索结果只作为可追溯上下文；当前版本不让相似度决定指标，也不把文档当 SQL。
    result = execute_intent(intent, cards)
    if not result["ok"]:
        steps.append({"tool": "query_metric", "status": "rejected", "output": result.get("errors", [])})
        return {"ok": False, "stage": result["stage"], "message": "；".join(result.get("errors", [])), "steps": steps}
    steps.append({"tool": "query_metric", "status": "completed", "output": {
        "metric_id": intent["metric_id"], "value": result["result"]["value"],
        "unit": result["result"]["unit"], "filters": intent["filters"]}})
    card = result["metric_card"]
    answer = f"{card['name']}：{result['display_value']}。统计期间：{intent['start']} 至 {intent['end']}。"
    if intent["filters"]:
        answer += "筛选：" + "、".join(f"{x['field']}={x['value']}" for x in intent["filters"]) + "。"
    answer += f"统计粒度：{card['grain']}；时间字段：{card['time_field']}。"
    steps.append({"tool": "compose_answer", "status": "completed", "output": answer})
    return {"ok": True, "stage": "completed", "answer": answer, "intent_source": source,
            "metric_card": card, "retrieval_role": "上下文展示，当前不决定指标选择",
            "steps": steps}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--intent-json", help="包含结构化意图的 JSON 文件")
    args = parser.parse_args()
    intent = json.loads(open(args.intent_json, encoding="utf-8").read()) if args.intent_json else None
    print(json.dumps(run_workflow(args.question, intent), ensure_ascii=False, indent=2))
