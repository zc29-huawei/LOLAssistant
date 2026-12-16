from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class QdrantStore:
    """Manages the `hextech_children` Qdrant collection with Dense + Sparse hybrid search."""

    def __init__(self, settings: Settings | None = None, client: QdrantClient | None = None):
        self.settings = settings or get_settings()
        self.collection_name = self.settings.qdrant_collection
        self.embedding_dim = self.settings.embedding_dim
        self._client = client

    @property
    def client(self) -> QdrantClient:
        if self._client is None:
            mode = self.settings.qdrant_mode
            if mode == "memory":
                self._client = QdrantClient(":memory:")
            elif mode == "local":
                path: Path = self.settings.resolved_qdrant_local_path
                path.mkdir(parents=True, exist_ok=True)
                self._client = QdrantClient(path=str(path))
            else:
                self._client = QdrantClient(url=self.settings.qdrant_url, timeout=30.0)
        return self._client

    def ensure_collection(self) -> None:
        if not self.client.collection_exists(self.collection_name):
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config={
                    "dense": models.VectorParams(
                        size=self.embedding_dim,
                        distance=models.Distance.COSINE,
                    )
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(),
                },
            )
            logger.info("Created Qdrant collection '%s'", self.collection_name)

        # Payload indexes speed up server-side filtering & cascade delete
        if self.settings.qdrant_mode == "server":
            for field_name in ("doc_id", "parent_id", "hero_tags", "augment_tags", "patch_version"):
                try:
                    self.client.create_payload_index(
                        collection_name=self.collection_name,
                        field_name=field_name,
                        field_schema=models.PayloadSchemaType.KEYWORD,
                    )
                except Exception as exc:  # pragma: no cover - idempotent index creation
                    logger.debug("Payload index '%s' setup note: %s", field_name, exc)

    def upsert_children(self, items: list[dict[str, Any]], batch_size: int = 64) -> int:
        if not items:
            return 0
        self.ensure_collection()
        total = 0
        for start in range(0, len(items), batch_size):
            batch = items[start : start + batch_size]
            points = [
                models.PointStruct(
                    id=item["child_id"],
                    vector={
                        "dense": item["dense"],
                        "sparse": models.SparseVector(
                            indices=item["sparse_indices"],
                            values=item["sparse_values"],
                        ),
                    },
                    payload=item["payload"],
                )
                for item in batch
            ]
            self.client.upsert(collection_name=self.collection_name, points=points, wait=True)
            total += len(points)
        return total

    def hybrid_search_children(
        self,
        dense_vec: list[float],
        sparse_indices: list[int],
        sparse_values: list[float],
        top_k: int = 20,
        hero_ids: list[str] | None = None,
        augment_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not self.client.collection_exists(self.collection_name):
            return []

        prefetch: list[models.Prefetch] = [
            models.Prefetch(query=dense_vec, using="dense", limit=top_k)
        ]
        if sparse_indices and sparse_values:
            prefetch.append(
                models.Prefetch(
                    query=models.SparseVector(indices=sparse_indices, values=sparse_values),
                    using="sparse",
                    limit=top_k,
                )
            )

        # Entity-boosted prefetch leg: elevates chunks tagged with queried heroes/augments via RRF
        should_conditions: list[models.Condition] = []
        if hero_ids:
            should_conditions.append(
                models.FieldCondition(
                    key="hero_tags",
                    match=models.MatchAny(any=list(hero_ids)),
                )
            )
        if augment_ids:
            should_conditions.append(
                models.FieldCondition(
                    key="augment_tags",
                    match=models.MatchAny(any=list(augment_ids)),
                )
            )
        if should_conditions:
            prefetch.append(
                models.Prefetch(
                    query=dense_vec,
                    using="dense",
                    filter=models.Filter(should=should_conditions),
                    limit=top_k,
                )
            )

        response = self.client.query_points(
            collection_name=self.collection_name,
            prefetch=prefetch,
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=top_k,
            with_payload=True,
        )

        hits: list[dict[str, Any]] = []
        for point in response.points:
            payload = dict(point.payload or {})
            hits.append(
                {
                    "child_id": str(point.id),
                    "rrf_score": round(float(point.score or 0.0), 6),
                    "doc_id": payload.get("doc_id", ""),
                    "parent_id": payload.get("parent_id", ""),
                    "doc_title": payload.get("doc_title", ""),
                    "section_path": payload.get("section_path", ""),
                    "chunk_index": payload.get("chunk_index", 0),
                    "patch_version": payload.get("patch_version"),
                    "hero_tags": list(payload.get("hero_tags") or []),
                    "augment_tags": list(payload.get("augment_tags") or []),
                }
            )
        return hits

    def delete_by_doc_id(self, doc_id: str) -> None:
        if not self.client.collection_exists(self.collection_name):
            return
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="doc_id",
                            match=models.MatchValue(value=doc_id),
                        )
                    ]
                )
            ),
            wait=True,
        )

    def count_points(self) -> int:
        if not self.client.collection_exists(self.collection_name):
            return 0
        res = self.client.count(collection_name=self.collection_name, exact=True)
        return int(res.count)

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                logger.debug("Ignored error while closing Qdrant client", exc_info=True)
            finally:
                self._client = None

    def health_check(self) -> dict[str, Any]:
        try:
            exists = self.client.collection_exists(self.collection_name)
            count = self.count_points() if exists else 0
            return {
                "ok": True,
                "mode": self.settings.qdrant_mode,
                "collection": self.collection_name,
                "collection_exists": exists,
                "points_count": count,
            }
        except Exception as exc:
            return {
                "ok": False,
                "mode": self.settings.qdrant_mode,
                "error": str(exc),
            }
