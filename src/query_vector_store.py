from __future__ import annotations

import json
import math
import re

from project_paths import DATA_DIR


STORE_PATH = DATA_DIR / "vector_store.json"


def ngrams(text: str) -> list[str]:
    text = re.sub(r"\s+", "", text.lower())
    grams = []
    for size in (2, 3, 4):
        grams.extend(text[i:i + size] for i in range(max(0, len(text) - size + 1)))
    return grams


def embed(text: str, store: dict) -> dict[str, float]:
    grams = ngrams(text)
    counts = {}
    for gram in grams:
        if gram in store["vocab"]:
            counts[gram] = counts.get(gram, 0) + 1
    if not counts:
        return {}
    max_count = max(counts.values())
    weights = {str(store["vocab"][gram]): (count / max_count) * store["idf"][gram] for gram, count in counts.items()}
    norm = math.sqrt(sum(value * value for value in weights.values())) or 1
    return {key: value / norm for key, value in weights.items()}


def cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    return sum(value * right.get(key, 0.0) for key, value in left.items())


def retrieve(query: str, top_k: int = 5) -> dict:
    store = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    query_vector = embed(query, store)
    docs = {item["document_id"]: item for item in store["documents"]}
    ranked = []
    for vector in store["vectors"]:
        ranked.append({"score": round(cosine(query_vector, vector["weights"]), 6), "document": docs[vector["document_id"]]})
    ranked.sort(key=lambda item: (-item["score"], item["document"]["document_id"]))
    return {"query": query, "top_k": top_k, "matches": ranked[:top_k]}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="查询本地 TF-IDF 向量库")
    parser.add_argument("query", help="自然语言查询")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(retrieve(args.query, args.top_k), ensure_ascii=False, indent=2))
