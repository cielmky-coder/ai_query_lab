from __future__ import annotations

import json
import re
from pathlib import Path

from project_paths import CONFIG_DIR


ONTOLOGY_PATH = CONFIG_DIR / "ontology.json"
CARDS_PATH = CONFIG_DIR / "metric_cards.json"
SEMANTICS_PATH = CONFIG_DIR / "semantic_layer.json"
OUTPUT_PATH = CONFIG_DIR / "metadata_graph.json"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def field_name(time_field: str) -> str:
    return time_field.split(".", 1)[1] if "." in time_field else time_field


def tokenize(text: str) -> list[str]:
    return [item for item in re.split(r"[^\w\u4e00-\u9fff]+", text.lower()) if item]


def build_graph() -> dict:
    ontology = load_json(ONTOLOGY_PATH)
    cards = load_json(CARDS_PATH)
    semantics = load_json(SEMANTICS_PATH)
    nodes: list[dict] = []
    edges: list[dict] = []

    concepts = {item["concept_id"]: item for item in ontology["concepts"]}
    semantic_metrics = {item["metric_id"]: item for item in semantics["metrics"]}
    table_to_concept = {}
    for concept in ontology["concepts"]:
        node_id = f"concept:{concept['concept_id']}"
        nodes.append({
            "id": node_id,
            "type": "concept",
            "name": concept["name"],
            "aliases": concept.get("aliases", []),
            "description": concept.get("description", ""),
            "grain": concept.get("grain"),
        })
        if concept.get("table"):
            table_to_concept[concept["table"]] = concept["concept_id"]
            table_id = f"table:{concept['table']}"
            nodes.append({
                "id": table_id,
                "type": "table",
                "name": concept["table"],
                "description": concept.get("description", ""),
                "grain": concept.get("grain"),
            })
            edges.append({"source": node_id, "type": "implemented_by", "target": table_id})
            for field in concept.get("important_fields", []):
                field_id = f"field:{concept['table']}.{field}"
                nodes.append({"id": field_id, "type": "field", "name": field, "table": concept["table"]})
                edges.append({"source": table_id, "type": "contains", "target": field_id})

    for relation in ontology.get("relations", []):
        source = f"concept:{relation['source']}"
        target = f"concept:{relation['target']}"
        if source in {n["id"] for n in nodes} and target in {n["id"] for n in nodes}:
            edges.append({"source": source, "type": relation["type"], "target": target})

    for card in cards:
        metric_id = f"metric:{card['metric_id']}"
        semantic = semantic_metrics.get(card["metric_id"], {})
        nodes.append({
            "id": metric_id,
            "type": "metric",
            "name": card["name"],
            "aliases": semantic.get("aliases", []) + tokenize(" ".join(card.get("examples", []))),
            "description": card.get("purpose", ""),
            "grain": card.get("grain"),
            "formula": card.get("formula", ""),
            "subject_concept": semantic.get("subject_concept"),
            "aggregation": semantic.get("aggregation"),
            "unit": semantic.get("unit"),
        })
        for table in card.get("source_tables", []):
            table_id = f"table:{table}"
            edges.append({"source": metric_id, "type": "reads", "target": table_id})
            concept_id = table_to_concept.get(table)
            if concept_id:
                edges.append({"source": metric_id, "type": "measures", "target": f"concept:{concept_id}"})
        for dimension_id in semantic.get("dimensions", []):
            dimension = next(item for item in semantics["dimensions"] if item["dimension_id"] == dimension_id)
            dimension_node = f"dimension:{dimension_id}"
            if not any(node["id"] == dimension_node for node in nodes):
                nodes.append({"id": dimension_node, "type": "dimension", "name": dimension["name"], "aliases": dimension.get("aliases", []), "field": dimension["field"], "value_type": dimension["value_type"]})
            edges.append({"source": metric_id, "type": "supports_dimension", "target": dimension_node})
        time_field = card.get("time_field", "")
        for part in time_field.split("/"):
            part = part.strip()
            if "." in part:
                edges.append({"source": metric_id, "type": "uses_time_field", "target": f"field:{part}"})

    return {
        "graph_name": "lending_metadata_graph",
        "version": "0.1",
        "description": "由本体和指标卡生成的轻量元数据图。用于候选检索、解释指标来源和检查统计边界。",
        "nodes": nodes,
        "edges": edges,
    }


if __name__ == "__main__":
    graph = build_graph()
    OUTPUT_PATH.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Semantic layer built: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")
    print(f"Output: {OUTPUT_PATH}")
