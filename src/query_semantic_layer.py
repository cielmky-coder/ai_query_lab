from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from project_paths import CONFIG_DIR


GRAPH_PATH = CONFIG_DIR / "metadata_graph.json"


def tokens(text: str) -> set[str]:
    return {item for item in re.split(r"[^\w\u4e00-\u9fff]+", text.lower()) if item}


def search(query: str, limit: int = 5) -> list[dict]:
    graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    query_tokens = tokens(query)
    results = []
    for node in graph["nodes"]:
        searchable = " ".join([
            node.get("name", ""),
            node.get("description", ""),
            " ".join(node.get("aliases", [])),
            node.get("formula", ""),
            node.get("grain", "") or "",
        ]).lower()
        score = sum(1 for item in query_tokens if item in searchable)
        if score:
            results.append({"score": score, "node": node})
    return sorted(results, key=lambda item: (-item["score"], item["node"]["type"], item["node"]["id"]))[:limit]


def neighbors(node_id: str) -> list[dict]:
    graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    related = []
    for edge in graph["edges"]:
        if edge["source"] == node_id or edge["target"] == node_id:
            related.append(edge)
    return related


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="查询借贷业务语义层和元数据图")
    parser.add_argument("query", help="业务词或自然语言问题")
    args = parser.parse_args()
    matches = search(args.query)
    print(json.dumps({"query": args.query, "matches": matches}, ensure_ascii=False, indent=2))
    for item in matches[:3]:
        print(f"\n[{item['node']['id']}] 关联关系")
        print(json.dumps(neighbors(item["node"]["id"]), ensure_ascii=False, indent=2))
