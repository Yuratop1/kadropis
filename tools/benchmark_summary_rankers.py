"""Compare two optional extractive rankers on archived Russian lessons. Research dependencies only."""

import argparse
import json
import random
from pathlib import Path

import numpy as np
import onnxruntime as ort
from sumy.summarizers.lex_rank import LexRankSummarizer
from tokenizers import Tokenizer

from tools.compare_russian_lessons import published_module, save


def graph_scores(texts, tokenize):
    lex = LexRankSummarizer()
    tokens = [tokenize(t) for t in texts]
    matrix = lex._create_matrix(tokens, lex.threshold, lex._compute_tf(tokens), lex._compute_idf(tokens))
    return lex.power_method(matrix, lex.epsilon)


def embedding_vectors(texts, session, tokenizer):
    embeddings = []
    for offset in range(0, len(texts), 24):
        enc = tokenizer.encode_batch(texts[offset:offset + 24])
        values = {"input_ids": [e.ids for e in enc], "attention_mask": [e.attention_mask for e in enc],
                  "token_type_ids": [e.type_ids for e in enc]}
        batch = {i.name: np.array(values[i.name], dtype=np.int64) for i in session.get_inputs()}
        representation = session.run(None, batch)[0]
        cls = representation[:, 0, :] if representation.ndim == 3 else representation
        embeddings.append(cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-8))
    return np.vstack(embeddings)


def pick(texts, word_counts, limit, scores, similarities=None):
    remaining = limit - 1  # one word in the section title
    available = set(range(len(texts)))
    selected = []
    while available:
        ranked = scores
        if similarities is not None and selected:
            ranked = 0.65 * scores - 0.35 * similarities[:, selected].max(axis=1)
        feasible = [i for i in available if word_counts[i] <= remaining]
        if not feasible:
            break
        index = max(feasible, key=lambda i: (ranked[i], -i))
        selected.append(index)
        remaining -= word_counts[index]
        available = {i for i in available if texts[i] != texts[index]}
    return sorted(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Directory with model.onnx and tokenizer.json")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    spec = json.loads(args.reference.read_bytes())
    beta = published_module("selection", "beta4")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    session = ort.InferenceSession(str(args.model / "model.onnx"), sess_options=opts, providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(args.model / "tokenizer.json"))
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    tokenizer.enable_truncation(max_length=512)
    panel, key, totals = [], {}, []
    rng = random.Random(585113)
    for ref in spec["lessons"]:
        lesson = json.loads((args.cache / ref["id"] / "lesson.json").read_bytes())
        extracts, _ = beta["_article_extracts"](lesson["sentences"])
        texts = [s["text"] for s in extracts]
        words = beta["_WORD"]
        costs = [len(words.findall(t)) for t in texts]
        lex = graph_scores(texts, beta["_tokens"])
        vectors = embedding_vectors(texts, session, tokenizer)
        gram = vectors @ vectors.T
        center = gram.mean(axis=1)
        for budget in (55, 125):
            external = {
                "sumy_lexrank": pick(texts, costs, budget, lex),
                "rubert_mmr": pick(texts, costs, budget, center, gram),
            }
            variants = {v: [{"title": "Конспект", "bullets": [texts[i] for i in ids]}] for v, ids in external.items()}
            variants["beta4"] = [{"title": s["title"], "bullets": s["bullets"]}
                                 for s in beta["select"](lesson, "words", budget)["sections"]]
            for name, sections in variants.items():
                count = sum(len(words.findall(t)) for s in sections for t in (s["title"], *s["bullets"]))
                if count > budget:
                    raise ValueError(f"{name} exceeded word limit")
                label = f"{rng.getrandbits(64):016x}"
                key[label] = [ref["id"], budget, name]
                panel.append({"id": label, "topics": [t["description"] for t in ref["topics"]], "summary": sections})
                totals.append({"lesson": ref["id"], "budget": budget, "method": name, "words": count})
    rng.shuffle(panel)
    save(args.out / "blind.json", panel)
    save(args.out / "key.json", key)
    save(args.out / "volumes.json", totals)


if __name__ == "__main__":
    main()
