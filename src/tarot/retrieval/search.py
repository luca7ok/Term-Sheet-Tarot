import importlib
from collections.abc import Callable
from enum import StrEnum

from qdrant_client import QdrantClient, models

from tarot.ingest.index import (
    SPARSE_VECTOR_NAME,
    Embedder,
    bm25_query_vector,
    require_sparse_vector,
)
from tarot.schemas import ChunkingVariant, ComponentVersion, TarotModel

QUERY_PREFIX = (
    "Instruct: Given a question about a legal contract, retrieve the clause that answers it\n"
    "Query: "
)
RERANK_INSTRUCTION = "Given a question about a legal contract, retrieve the clause that answers it"
RERANKER_MODEL_NAME = "Qwen/Qwen3-Reranker-0.6B"
RERANKER_MODEL = ComponentVersion(
    name=RERANKER_MODEL_NAME,
    version="6e9e69830b95c52b5fd889b7690dda3329508de3",
)
RRF_LIMIT = 50

Reranker = Callable[[str, list[str]], list[float]]


class SearchMode(StrEnum):
    DENSE = "dense"
    HYBRID = "hybrid"
    HYBRID_RERANK = "hybrid_rerank"


DEFAULT_MODE = SearchMode.DENSE


class Hit(TarotModel):
    chunk_id: str
    score: float
    section_path: list[str]
    span_start: int
    span_end: int
    text: str


def qwen_reranker(
    batch_size: int = 8,
    allow_cpu: bool = False,
    *,
    revision: str = RERANKER_MODEL.version,
) -> Reranker:
    """Load Qwen/Qwen3-Reranker-0.6B using its causal-LM yes/no logit scoring format."""
    torch = importlib.import_module("torch")
    transformers = importlib.import_module("transformers")

    if torch.backends.mps.is_available():
        device, dtype = "mps", torch.float16
    elif torch.cuda.is_available():
        device, dtype = "cuda", torch.bfloat16
    elif allow_cpu:
        device, dtype = "cpu", None
    else:
        raise RuntimeError("no MPS or CUDA device, CPU is ~30x slower, pass allow_cpu=True")

    tokenizer = transformers.AutoTokenizer.from_pretrained(
        RERANKER_MODEL.name, padding_side="left", revision=revision
    )
    model_kwargs = {"revision": revision}
    if dtype is not None:
        model_kwargs["dtype"] = dtype
    model = (
        transformers.AutoModelForCausalLM.from_pretrained(RERANKER_MODEL.name, **model_kwargs)
        .to(device)
        .eval()
    )
    token_false_id = tokenizer.convert_tokens_to_ids("no")
    token_true_id = tokenizer.convert_tokens_to_ids("yes")
    max_length = 8192
    prefix = (
        "<|im_start|>system\n"
        "Judge whether the Document meets the requirements based on the Query and the Instruct "
        'provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
        "<|im_start|>user\n"
    )
    suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    prefix_tokens = tokenizer.encode(prefix, add_special_tokens=False)
    suffix_tokens = tokenizer.encode(suffix, add_special_tokens=False)
    body_budget = max_length - len(prefix_tokens) - len(suffix_tokens)

    def score_batch(query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        scores: list[float] = []
        pairs = [
            f"<Instruct>: {RERANK_INSTRUCTION}\n<Query>: {query}\n<Document>: {doc}"
            for doc in documents
        ]
        for start in range(0, len(pairs), batch_size):
            encoded = tokenizer(
                pairs[start : start + batch_size],
                padding=False,
                truncation="longest_first",
                return_attention_mask=False,
                max_length=body_budget,
            )
            encoded["input_ids"] = [
                prefix_tokens + ids + suffix_tokens for ids in encoded["input_ids"]
            ]
            batch = tokenizer.pad(encoded, padding=True, return_tensors="pt")
            batch = {key: value.to(device) for key, value in batch.items()}
            with torch.no_grad():
                logits = model(**batch, logits_to_keep=1, use_cache=False).logits[:, -1, :]
                stacked = torch.stack(
                    [logits[:, token_false_id], logits[:, token_true_id]], dim=1
                ).float()
                probs = torch.nn.functional.log_softmax(stacked, dim=1)[:, 1].exp().tolist()
            scores.extend(float(p) for p in probs)
        return scores

    return score_batch


def _to_hit(point: models.ScoredPoint, *, score: float | None = None) -> Hit:
    payload = point.payload or {}
    return Hit(
        chunk_id=str(point.id),
        score=point.score if score is None else score,
        **{f: payload[f] for f in Hit.model_fields.keys() - {"chunk_id", "score"}},
    )


def _candidate_text(point: models.ScoredPoint) -> str:
    payload = point.payload or {}
    text = str(payload["text"])
    header = payload.get("header")
    return f"{header}\n\n{text}" if header else text


def search(
    qdrant: QdrantClient,
    embed: Embedder,
    variant: ChunkingVariant,
    document_id: str,
    query: str,
    k: int,
    *,
    mode: SearchMode | str = DEFAULT_MODE,
    rerank: Reranker | None = None,
) -> list[Hit]:
    search_mode = SearchMode(mode)
    collection = f"chunks_{variant}"
    scope = models.Filter(
        must=models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
    )
    if search_mode is SearchMode.DENSE:
        found = qdrant.query_points(
            collection,
            query=embed([QUERY_PREFIX + query])[0],
            using="dense",
            query_filter=scope,
            limit=k,
        )
        return [_to_hit(h) for h in found.points]

    require_sparse_vector(qdrant, collection)
    if search_mode is SearchMode.HYBRID_RERANK and rerank is None:
        raise ValueError("hybrid_rerank mode requires a reranker")
    if k <= 0:
        return []

    pool_limit = RRF_LIMIT if search_mode is SearchMode.HYBRID_RERANK else max(RRF_LIMIT, k)
    found = qdrant.query_points(
        collection,
        prefetch=[
            models.Prefetch(
                query=embed([QUERY_PREFIX + query])[0],
                using="dense",
                filter=scope,
                limit=pool_limit,
            ),
            models.Prefetch(
                query=bm25_query_vector(query),
                using=SPARSE_VECTOR_NAME,
                filter=scope,
                limit=pool_limit,
            ),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=k if search_mode is SearchMode.HYBRID else RRF_LIMIT,
    )
    if search_mode is SearchMode.HYBRID or not found.points:
        return [_to_hit(h) for h in found.points]

    assert rerank is not None
    scores = rerank(query, [_candidate_text(h) for h in found.points])
    if len(scores) != len(found.points):
        raise ValueError(
            f"reranker returned {len(scores)} scores for {len(found.points)} candidates"
        )
    ranked = sorted(zip(scores, found.points, strict=True), key=lambda pair: pair[0], reverse=True)
    return [_to_hit(h, score=score) for score, h in ranked[:k]]
