from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.db.models import Base, ChildChunk, Document, ParentChunk, QueryTrace
from app.db.qdrant_store import QdrantStore
from app.db.session import get_engine
from app.ingestion.chunker import split_parent_child
from app.ingestion.cleaner import clean_markdown
from app.ingestion.parsers import parse_file
from app.main import create_app
from app.models.bge_embedder import EncodedVector


def _char_ngrams(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", "", text.lower())
    grams: list[str] = []
    for n in (1, 2):
        for i in range(max(0, len(cleaned) - n + 1)):
            grams.append(cleaned[i : i + n])
    return grams


class DeterministicEmbedder:
    """Fast deterministic Dense(1024) + Sparse embedder for unit/integration tests."""

    def __init__(self, dim: int = 1024):
        self.dim = dim

    def device_info(self) -> str:
        return "test-deterministic"

    def encode_texts(self, texts: list[str]) -> list[EncodedVector]:
        results: list[EncodedVector] = []
        for text in texts:
            dense = [0.0] * self.dim
            sparse_map: dict[int, float] = {}
            for gram in _char_ngrams(text):
                h = int(hashlib.md5(gram.encode("utf-8")).hexdigest()[:8], 16)
                dense[h % self.dim] += 1.0
                s_idx = h % 50000
                sparse_map[s_idx] = sparse_map.get(s_idx, 0.0) + 1.0
            norm = math.sqrt(sum(v * v for v in dense)) or 1.0
            dense = [v / norm for v in dense]
            sorted_sparse = sorted(sparse_map.items())
            results.append(
                EncodedVector(
                    dense=dense,
                    sparse_indices=[k for k, _ in sorted_sparse],
                    sparse_values=[v for _, v in sorted_sparse],
                )
            )
        return results


class LexicalOverlapReranker:
    """Deterministic lexical overlap reranker returning scores in [0, 1]."""

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        q_grams = set(_char_ngrams(query))
        if not q_grams:
            return [0.0 for _ in passages]
        scores: list[float] = []
        for p in passages:
            p_grams = set(_char_ngrams(p))
            overlap = len(q_grams & p_grams) / max(1, len(q_grams))
            scores.append(min(1.0, round(overlap * 1.4, 4)))
        return scores


class FakeLLMClient:
    def is_configured(self) -> bool:
        return True

    def chat(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        if "检索词规范化" in system_prompt or "放宽" in system_prompt:
            first_line = user_prompt.splitlines()[0].replace("玩家提问：", "").replace("原问题：", "")
            return first_line.strip()
        return (
            "### 一、推荐结论与刷新建议\n"
            "优先选择 **珠光护手** [1]，若对面多前排消耗则选 **尤里卡** [1]。\n\n"
            "### 二、核心机制与英雄联动解析\n"
            "拉克丝全技能均吃非持续性技能暴击加成 [1]。"
        )


@pytest.fixture()
def test_app(tmp_path: Path):
    project_root = tmp_path / "project"
    (project_root / "data" / "seed_docs").mkdir(parents=True)
    (project_root / "data" / "extracted_urls").mkdir(parents=True)
    (project_root / "data" / "uploads").mkdir(parents=True)
    (project_root / "data" / "cleaned").mkdir(parents=True)

    # Copy real seed docs from repository into temp project root
    repo_seeds = Path(__file__).resolve().parents[2] / "data" / "seed_docs"
    for seed_file in repo_seeds.glob("*.md"):
        (project_root / "data" / "seed_docs" / seed_file.name).write_text(
            seed_file.read_text(encoding="utf-8"), encoding="utf-8"
        )

    db_path = tmp_path / "test_hextech.db"
    settings = Settings(
        project_root=project_root,
        database_url=f"sqlite:///{db_path.as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_children_test",
        embedding_dim=1024,
        rerank_score_threshold=0.25,
    )
    store = QdrantStore(settings=settings)
    app = create_app(
        settings=settings,
        qdrant_store=store,
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
    )
    Base.metadata.create_all(bind=get_engine())
    store.ensure_collection()
    return app


def test_docx_parser_cleaner_and_contextual_chunking(tmp_path: Path):
    docx_path = tmp_path / "garen_guide.docx"
    d = docx.Document()
    d.add_heading("盖伦海克斯攻略", level=1)
    d.add_heading("核心强化组合", level=2)
    d.add_paragraph("一板一眼配合E技能转圈暴击伤害极高，逃跑计划弥补短腿容易被风筝的缺陷。")
    tbl = d.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "海克斯名称"
    tbl.rows[0].cells[1].text = "评级"
    tbl.rows[1].cells[0].text = "一板一眼"
    tbl.rows[1].cells[1].text = "T0"
    d.save(str(docx_path))

    parsed = parse_file(docx_path, "garen_guide.docx")
    assert parsed.title == "盖伦海克斯攻略"
    assert "| 海克斯名称 | 评级 |" in parsed.raw_text

    cleaned = clean_markdown(parsed.raw_text)
    assert cleaned.cleaned_char_count > 0

    parents = split_parent_child(
        cleaned.cleaned_markdown,
        doc_title=parsed.title,
        parent_size=400,
        parent_overlap=50,
        child_size=120,
        child_overlap=20,
    )
    assert len(parents) >= 1
    assert any("核心强化组合" in p.section_path for p in parents)
    for parent in parents:
        assert len(parent.children) >= 1
        for child in parent.children:
            assert child.embedded_content.startswith(f"[{parsed.title}")
            assert child.raw_content in child.embedded_content


def test_end_to_end_ingest_hybrid_search_rag_and_cascade_delete(test_app):
    with TestClient(test_app) as client:
        # 1. List seed docs
        seed_resp = client.get("/api/extractor/seed-files")
        assert seed_resp.status_code == 200
        seed_files = seed_resp.json()["files"]
        assert len(seed_files) == 3

        # 2. Ingest all 3 seed docs through unified Stage 2 pipeline
        ingested_ids: list[str] = []
        for sf in seed_files:
            res = client.post(
                "/api/documents/ingest-server-file",
                json={
                    "filename": sf["filename"],
                    "source": "seed",
                    "parent_chunk_size": 700,
                    "parent_chunk_overlap": 80,
                    "child_chunk_size": 180,
                    "child_chunk_overlap": 30,
                    "force_overwrite": False,
                },
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["status"] == "ready"
            assert body["parent_count"] > 0
            assert body["child_count"] > 0
            ingested_ids.append(body["id"])

        # Duplicate upload without force_overwrite must return 409
        dup_res = client.post(
            "/api/documents/ingest-server-file",
            json={"filename": seed_files[0]["filename"], "source": "seed"},
        )
        assert dup_res.status_code == 409

        # 3. Inspect document lineage (parent -> child tree)
        detail = client.get(f"/api/documents/{ingested_ids[0]}")
        assert detail.status_code == 200
        detail_json = detail.json()
        assert len(detail_json["parent_chunks"]) == detail_json["parent_count"]
        first_child = detail_json["parent_chunks"][0]["child_chunks"][0]
        assert first_child["embedded_content"].startswith("[")

        # 4. Ask advisor (hit-evidence path with alias expansion 光辉 -> 拉克丝)
        ask_res = client.post(
            "/api/chat/ask",
            json={"query": "光辉同时刷出珠光护手和尤里卡怎么选？"},
        )
        assert ask_res.status_code == 200, ask_res.text
        ask_json = ask_res.json()
        assert ask_json["route_decision"] in ("answered", "retried_and_answered")
        assert len(ask_json["citations"]) >= 1
        assert ask_json["trace_id"]
        assert len(ask_json["trace"]["retrieved_children"]) > 0
        assert len(ask_json["trace"]["reranked_parents"]) > 0

        # 5. Ask completely unrelated query -> verify retry -> fallback_no_evidence
        fb_res = client.post(
            "/api/chat/ask",
            json={"query": "量子纠缠与微积分偏导数怎么证明"},
        )
        assert fb_res.status_code == 200, fb_res.text
        fb_json = fb_res.json()
        assert fb_json["route_decision"] == "fallback_no_evidence"
        assert fb_json["citations"] == []
        assert len(fb_json["trace"]["rewritten_queries"]) == 2  # initial + 1 retry

        # 6. Verify QueryTrace persistence & trace replay API
        traces_res = client.get("/api/traces")
        assert traces_res.status_code == 200
        assert len(traces_res.json()["traces"]) == 2

        trace_detail = client.get(f"/api/traces/{ask_json['trace_id']}")
        assert trace_detail.status_code == 200
        assert trace_detail.json()["user_query"] == "光辉同时刷出珠光护手和尤里卡怎么选？"

        # 7. Cascade delete document -> verify PG & Qdrant both cleaned
        services = test_app.state.services
        before_qdrant = services.qdrant_store.count_points()
        target_doc_id = ingested_ids[0]
        del_res = client.delete(f"/api/documents/{target_doc_id}")
        assert del_res.status_code == 200
        after_qdrant = services.qdrant_store.count_points()
        assert after_qdrant < before_qdrant

        with services.session_factory() as db:
            assert db.get(Document, target_doc_id) is None
            assert db.scalar(select(func.count(ParentChunk.id)).where(ParentChunk.doc_id == target_doc_id)) == 0
            assert db.scalar(select(func.count(ChildChunk.id)).where(ChildChunk.doc_id == target_doc_id)) == 0
            assert db.scalar(select(func.count(QueryTrace.id))) == 2
