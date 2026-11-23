from __future__ import annotations

import json
import math
import re
from collections import Counter

from project_paths import CONFIG_DIR, DATA_DIR


CARDS_PATH = CONFIG_DIR / "metric_cards.json"
ONTOLOGY_PATH = CONFIG_DIR / "ontology.json"
SEMANTICS_PATH = CONFIG_DIR / "semantic_layer.json"
OUTPUT_PATH = DATA_DIR / "vector_store.json"


def ngrams(text: str) -> list[str]:
    text = re.sub(r"\s+", "", text.lower())
    grams = []
    for size in (2, 3, 4):
        grams.extend(text[i:i + size] for i in range(max(0, len(text) - size + 1)))
    return grams


def load_documents() -> list[dict]:
    cards = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
    ontology = json.loads(ONTOLOGY_PATH.read_text(encoding="utf-8"))
    semantics = json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))
    semantic_map = {item["metric_id"]: item for item in semantics["metrics"]}
    documents = []
    for card in cards:
        semantic = semantic_map.get(card["metric_id"], {})
        text = "；".join([
            card["name"], card.get("purpose", ""), card.get("grain", ""),
            card.get("formula", ""), "；".join(card.get("examples", [])),
            "；".join(card.get("not_applicable", [])),
            "；".join(semantic.get("aliases", [])), semantic.get("aggregation", ""),
            semantic.get("population", ""), semantic.get("time_role", ""),
            "；".join(semantic.get("dimensions", [])), "；".join(semantic.get("ambiguity_terms", [])),
        ])
        documents.append({"document_id": f"metric:{card['metric_id']}", "type": "metric", "title": card["name"], "text": text, "source": "config/metric_cards.json"})
    for concept in ontology["concepts"]:
        text = "；".join([
            concept["name"], "；".join(concept.get("aliases", [])), concept.get("description", ""),
            concept.get("grain", ""), "；".join(concept.get("important_fields", [])),
            "；".join(item["type"] + " " + item["target"] for item in concept.get("relations", [])),
        ])
        documents.append({"document_id": f"concept:{concept['concept_id']}", "type": "concept", "title": concept["name"], "text": text, "source": "config/ontology.json"})
    return documents


def build() -> dict:
    documents = load_documents()
    doc_grams = [Counter(ngrams(item["text"])) for item in documents]
    df = Counter()
    for counts in doc_grams:
        df.update(counts.keys())
    vocab = {gram: index for index, gram in enumerate(sorted(df))}
    idf = {gram: math.log((1 + len(documents)) / (1 + count)) + 1 for gram, count in df.items()}
    vectors = []
    for item, counts in zip(documents, doc_grams):
        weights = {str(vocab[gram]): round((count / max(counts.values())) * idf[gram], 6) for gram, count in counts.items()}
        norm = math.sqrt(sum(value * value for value in weights.values())) or 1
        vectors.append({"document_id": item["document_id"], "weights": {key: round(value / norm, 6) for key, value in weights.items()}})
    return {"store_type": "local_tfidf_vector_store", "version": "0.1", "ngram_sizes": [2, 3, 4], "vocab": vocab, "idf": idf, "documents": documents, "vectors": vectors}


if __name__ == "__main__":
    store = build()
    OUTPUT_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Vector store built: {len(store['documents'])} documents, {len(store['vocab'])} features")
    print(f"Output: {OUTPUT_PATH}")
