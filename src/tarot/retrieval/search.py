from qdrant_client import QdrantClient, models

from tarot.ingest.index import Embedder
from tarot.schemas import ChunkingVariant, TarotModel

QUERY_PREFIX = (
    "Instruct: Given a question about a legal contract, retrieve the clause that answers it\n"
    "Query: "
)


class Hit(TarotModel):
    chunk_id: str
    score: float
    section_path: list[str]
    span_start: int
    span_end: int
    text: str


def search(
    qdrant: QdrantClient,
    embed: Embedder,
    variant: ChunkingVariant,
    document_id: str,
    query: str,
    k: int,
) -> list[Hit]:
    found = qdrant.query_points(
        f"chunks_{variant}",
        query=embed([QUERY_PREFIX + query])[0],
        using="dense",
        query_filter=models.Filter(
            must=models.FieldCondition(
                key="document_id", match=models.MatchValue(value=document_id)
            )
        ),
        limit=k,
    )
    return [
        Hit(
            chunk_id=str(h.id),
            score=h.score,
            **{f: (h.payload or {})[f] for f in Hit.model_fields.keys() - {"chunk_id", "score"}},
        )
        for h in found.points
    ]
