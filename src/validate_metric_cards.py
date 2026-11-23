from __future__ import annotations

import json
from pathlib import Path

from project_paths import CONFIG_DIR


CATALOG = CONFIG_DIR / "metric_catalog.json"
CARDS = CONFIG_DIR / "metric_cards.json"


REQUIRED = ["metric_id", "name", "purpose", "grain", "time_field", "formula", "source_tables", "valid_filters", "not_applicable", "examples"]


def main() -> None:
    catalog = {item["metric_id"] for item in json.loads(CATALOG.read_text(encoding="utf-8"))}
    cards = json.loads(CARDS.read_text(encoding="utf-8"))
    errors = []
    seen = set()
    for card in cards:
        metric_id = card.get("metric_id")
        if metric_id in seen:
            errors.append(f"duplicate metric_id: {metric_id}")
        seen.add(metric_id)
        missing = [field for field in REQUIRED if field not in card or not card[field]]
        if missing:
            errors.append(f"{metric_id} missing: {', '.join(missing)}")
        if metric_id not in catalog:
            errors.append(f"not in metric_catalog: {metric_id}")
    for metric_id in sorted(catalog - seen):
        errors.append(f"missing metric card: {metric_id}")
    if errors:
        print("Metric card validation failed")
        for error in errors:
            print(f"- {error}")
        raise SystemExit(1)
    print(f"Metric card validation passed: {len(cards)} cards")


if __name__ == "__main__":
    main()
