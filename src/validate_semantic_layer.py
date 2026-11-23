from __future__ import annotations

import json

from project_paths import CONFIG_DIR


CARDS_PATH = CONFIG_DIR / "metric_cards.json"
SEMANTICS_PATH = CONFIG_DIR / "semantic_layer.json"


def main() -> None:
    cards = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
    semantics = json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))
    card_ids = {item["metric_id"] for item in cards}
    semantic_ids = {item["metric_id"] for item in semantics["metrics"]}
    if card_ids != semantic_ids:
        raise SystemExit(f"Metric semantic coverage mismatch: cards={card_ids - semantic_ids}, semantics={semantic_ids - card_ids}")
    dimension_ids = {item["dimension_id"] for item in semantics["dimensions"]}
    for metric in semantics["metrics"]:
        unknown = set(metric["dimensions"]) - dimension_ids
        if unknown:
            raise SystemExit(f"Unknown dimensions for {metric['metric_id']}: {unknown}")
        if not metric.get("aliases") or not metric.get("measure_field") or not metric.get("aggregation"):
            raise SystemExit(f"Incomplete semantic definition: {metric['metric_id']}")
    for dimension in semantics["dimensions"]:
        unknown = set(dimension["allowed_metric_ids"]) - card_ids
        if unknown:
            raise SystemExit(f"Unknown metrics for {dimension['dimension_id']}: {unknown}")
    print(f"Semantic layer validation passed: {len(semantic_ids)} metrics, {len(dimension_ids)} dimensions, {len(semantics['clarification_rules'])} clarification rules")


if __name__ == "__main__":
    main()
