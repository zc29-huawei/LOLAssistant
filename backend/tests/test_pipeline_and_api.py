from __future__ import annotations

import hashlib
import math
import re
import socket
import sys
import threading
import time
import types
import warnings
from pathlib import Path

import docx
import httpx
import pymupdf
import pytest
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import app.main as main_module
from app.config import Settings
from app.db.models import Base, ChildChunk, Document, ParentChunk, QueryTrace
from app.db.qdrant_store import QdrantStore
from app.ingestion.chunker import split_parent_child
from app.ingestion.cleaner import clean_markdown
from app.ingestion.parsers import parse_file
from app.ingestion.url_extractor import extract_url_to_markdown
from app.main import _mask_db_url, create_app
from app.models.bge_embedder import BGEEmbedder, EncodedVector
from app.models.bge_reranker import BGEReranker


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
        rerank_score_threshold=0.35,
    )
    store = QdrantStore(settings=settings)
    app = create_app(
        settings=settings,
        qdrant_store=store,
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
    )
    Base.metadata.create_all(bind=app.state.services.engine)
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


def test_import_isolation_db_url_masking_and_cors(test_app):
    # Importing create_app must not eagerly instantiate module-level app
    assert main_module._default_app is None

    masked = _mask_db_url("postgresql+psycopg://hextech:p@ss!word@localhost:5432/hextech_rag")
    assert "p@ss!word" not in masked
    assert "localhost:5432/hextech_rag" in masked
    assert _mask_db_url("://not-a-valid-url") == "<invalid-database-url>"

    cors_middlewares = [m for m in test_app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors_middlewares) == 1
    assert cors_middlewares[0].kwargs.get("allow_credentials") is False


def test_chunker_code_fence_empty_headings_and_same_chapter_merge():
    md = """# 法师海克斯攻略总览

## 拉克丝（光辉女郎）

拉克丝适合高爆发与远程消耗。

### 海克斯优先级
1. 珠光护手：非持续技能暴击。
2. 尤里卡：法强转技能急速。

### 代码示例
```python
# 这是代码里的注释，不能被当作 Markdown 一级标题
damage = ap * 1.4
```
这段说明仍然属于拉克丝章节。

## 瑞兹（符文法师）

瑞兹拿到由心及物可以双属性互转，蓝量与血量同步暴涨。
"""
    parents = split_parent_child(
        md,
        doc_title="法师海克斯攻略总览",
        parent_size=700,
        parent_overlap=80,
        child_size=180,
        child_overlap=20,
    )
    # No heading-only fragment chunks (e.g. standalone "# 法师海克斯攻略总览")
    assert all(p.content.strip() != "# 法师海克斯攻略总览" for p in parents)
    # Code comment must never pollute section_path
    assert all("这是代码里的注释" not in p.section_path for p in parents)
    # Lux subsections fit in 700 chars and merge under Lux, while Ryze stays a distinct parent
    lux_parents = [p for p in parents if "拉克丝" in p.section_path]
    ryze_parents = [p for p in parents if "瑞兹" in p.section_path]
    assert len(lux_parents) == 1
    assert len(ryze_parents) == 1
    assert "瑞兹" not in lux_parents[0].content
    assert "这段说明仍然属于拉克丝章节" in lux_parents[0].content


def test_pdf_table_deduplication_and_no_fitz_warning(tmp_path: Path):
    pdf_path = tmp_path / "hextech_table.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Intro paragraph before table.")
    cells = [
        (pymupdf.Rect(50, 80, 180, 110), "Augment"),
        (pymupdf.Rect(180, 80, 310, 110), "Tier"),
        (pymupdf.Rect(50, 110, 180, 140), "JeweledGauntlet"),
        (pymupdf.Rect(180, 110, 310, 140), "SPlusTier"),
    ]
    for rect, label in cells:
        page.draw_rect(rect)
        page.insert_textbox(rect, label)
    page.insert_text((50, 180), "Outro paragraph after table.")
    doc.save(str(pdf_path))
    doc.close()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parsed = parse_file(pdf_path, "hextech_table.pdf")

    fitz_warnings = [w for w in caught if "fitz" in str(w.message).lower()]
    assert not fitz_warnings
    assert "Intro paragraph before table." in parsed.raw_text
    assert "Outro paragraph after table." in parsed.raw_text
    assert "|Augment|Tier|" in parsed.raw_text or "| Augment | Tier |" in parsed.raw_text
    # Table cell text must appear exactly once (not duplicated from raw blocks)
    assert parsed.raw_text.count("JeweledGauntlet") == 1
    assert parsed.raw_text.count("SPlusTier") == 1


def test_failed_ingest_recovery_status_filter_and_upload_limit(tmp_path: Path):
    class FlakyEmbedder(DeterministicEmbedder):
        def __init__(self):
            super().__init__(dim=1024)
            self.should_fail = True

        def encode_texts(self, texts: list[str]) -> list[EncodedVector]:
            if self.should_fail:
                raise RuntimeError("Simulated embedder failure")
            return super().encode_texts(texts)

    project_root = tmp_path / "proj"
    db_path = tmp_path / "fail_recovery.db"
    settings = Settings(
        project_root=project_root,
        database_url=f"sqlite:///{db_path.as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_fail_test",
        embedding_dim=1024,
        rerank_score_threshold=0.2,
        max_upload_size_bytes=2048,
    )
    embedder = FlakyEmbedder()
    store = QdrantStore(settings=settings)
    app = create_app(
        settings=settings,
        qdrant_store=store,
        embedder=embedder,
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
    )

    sample_md = "# 盖伦海克斯测试\n\n## 核心强化\n\n一板一眼配合E技能暴击输出极高。".encode("utf-8")

    with TestClient(app) as client:
        # Oversized upload must be rejected with HTTP 413
        oversized = client.post(
            "/api/documents/upload",
            files={"file": ("huge.md", b"a" * 3000, "text/markdown")},
        )
        assert oversized.status_code == 413

        # 1st upload fails during vectorization -> records status="failed" with 0 orphan chunks
        r1 = client.post(
            "/api/documents/upload",
            files={"file": ("garen.md", sample_md, "text/markdown")},
        )
        assert r1.status_code == 500
        with app.state.services.session_factory() as db:
            docs = db.scalars(select(Document)).all()
            assert len(docs) == 1
            assert docs[0].status == "failed"
            assert docs[0].parent_count == 0
            assert docs[0].child_count == 0
            assert db.scalar(select(func.count(ParentChunk.id))) == 0
            assert db.scalar(select(func.count(ChildChunk.id))) == 0

        # 2nd upload of exact same file WITHOUT force_overwrite succeeds after env is fixed
        embedder.should_fail = False
        r2 = client.post(
            "/api/documents/upload",
            files={"file": ("garen.md", sample_md, "text/markdown")},
            data={"force_overwrite": "false"},
        )
        assert r2.status_code == 200, r2.text
        doc_id = r2.json()["id"]
        assert r2.json()["status"] == "ready"

        # Mark doc as failed in DB while vectors still exist in Qdrant -> retrieval must filter it out
        with app.state.services.session_factory() as db:
            d = db.get(Document, doc_id)
            assert d is not None
            d.status = "failed"
            db.commit()

        ask_res = client.post("/api/chat/ask", json={"query": "盖伦一板一眼怎么玩"})
        assert ask_res.status_code == 200
        # Failed doc chunks must be strictly excluded from RAG retrieval
        assert ask_res.json()["trace"]["retrieved_children"] == []
        assert ask_res.json()["trace"]["recalled_parents"] == []
        assert ask_res.json()["route_decision"] == "structured_grounded"


def test_ssrf_blocking_and_webpage_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    out_dir = tmp_path / "extracted"

    for bad_url in (
        "http://127.0.0.1:6333/collections",
        "http://localhost:8000/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/admin",
        "http://[::1]:8000/",
        "http://user:pass@example.com/guide",
    ):
        with pytest.raises(ValueError, match="安全拦截"):
            extract_url_to_markdown(bad_url, out_dir)

    # Simulate public DNS resolution for example.com so offline tests validate redirect & size cap
    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        raise socket.gaierror(f"unmocked host: {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    # Redirect to loopback must be blocked on the redirect hop
    redirect_transport = httpx.MockTransport(
        lambda req: httpx.Response(302, headers={"Location": "http://127.0.0.1:6333/secret"})
    )
    with pytest.raises(ValueError, match="安全拦截"):
        extract_url_to_markdown("https://example.com/start", out_dir, transport=redirect_transport)

    # Oversized webpage response must be rejected during streaming
    big_html = "<html><body>" + ("海克斯大乱斗" * 500) + "</body></html>"
    oversize_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, headers={"Content-Type": "text/html"}, text=big_html)
    )
    with pytest.raises(ValueError, match="体积超过上限"):
        extract_url_to_markdown(
            "https://example.com/huge",
            out_dir,
            max_bytes=512,
            transport=oversize_transport,
        )


def test_langgraph_duplicate_retry_short_circuit_and_rerank_cache(tmp_path: Path):
    class CountingEmbedder(DeterministicEmbedder):
        def __init__(self):
            super().__init__(dim=1024)
            self.query_calls = 0
            self.counting = False

        def encode_texts(self, texts: list[str]) -> list[EncodedVector]:
            if self.counting:
                self.query_calls += 1
            return super().encode_texts(texts)

    class CountingReranker(LexicalOverlapReranker):
        def __init__(self):
            self.scored_passages_log: list[list[str]] = []

        def rerank(self, query: str, passages: list[str]) -> list[float]:
            self.scored_passages_log.append(list(passages))
            # Force low score so retry triggers
            return [0.05 for _ in passages]

    class BroadeningLLM(FakeLLMClient):
        def __init__(self, broaden: bool):
            self.broaden = broaden

        def chat(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
            if "放宽" in system_prompt and self.broaden:
                return "瑞兹 由心及物 盖伦 一板一眼"
            return super().chat(system_prompt, user_prompt, temperature)

    def make_env(broaden: bool):
        sub = tmp_path / ("broaden" if broaden else "dup")
        settings = Settings(
            project_root=sub,
            database_url=f"sqlite:///{(sub / 'rag.db').as_posix()}",
            qdrant_mode="memory",
            qdrant_collection=f"col_{'b' if broaden else 'd'}",
            embedding_dim=1024,
            rerank_score_threshold=0.5,
        )
        emb = CountingEmbedder()
        rr = CountingReranker()
        app = create_app(
            settings=settings,
            qdrant_store=QdrantStore(settings=settings),
            embedder=emb,
            reranker=rr,
            llm_client=BroadeningLLM(broaden=broaden),
        )
        return app, emb, rr

    doc_a = "# 盖伦攻略\n\n## 盖伦\n\n一板一眼让盖伦E技能转圈暴击。".encode("utf-8")
    doc_b = "# 瑞兹攻略\n\n## 瑞兹\n\n由心及物让瑞兹蓝量转血量。".encode("utf-8")

    # Case 1: Retry produces identical query -> short-circuits straight to fallback without 2nd retrieve/rerank
    app_dup, emb_dup, rr_dup = make_env(broaden=False)
    with TestClient(app_dup) as client:
        assert client.post("/api/documents/upload", files={"file": ("a.md", doc_a, "text/markdown")}).status_code == 200
        emb_dup.counting = True
        res = client.post("/api/chat/ask", json={"query": "完全无关的量子力学问题"})
        assert res.status_code == 200
        body = res.json()
        assert body["route_decision"] == "fallback_no_evidence"
        assert len(body["trace"]["rewritten_queries"]) == 2
        assert body["trace"]["rewritten_queries"][1]["skipped_duplicate"] is True
        assert emb_dup.query_calls == 1
        assert len(rr_dup.scored_passages_log) == 1

    # Case 2: Retry produces a new query -> cached parent_ids are NOT re-sent to reranker
    app_br, emb_br, rr_br = make_env(broaden=True)
    with TestClient(app_br) as client:
        assert client.post("/api/documents/upload", files={"file": ("a.md", doc_a, "text/markdown")}).status_code == 200
        assert client.post("/api/documents/upload", files={"file": ("b.md", doc_b, "text/markdown")}).status_code == 200
        emb_br.counting = True
        res = client.post("/api/chat/ask", json={"query": "盖伦"})
        assert res.status_code == 200
        body = res.json()
        assert body["route_decision"] == "fallback_no_evidence"
        assert emb_br.query_calls == 2
        # Every parent was already recalled in round 1 (only 2 total parents, top_k=20),
        # so round 2 must hit the rerank score cache completely and skip a 2nd reranker call!
        assert len(rr_br.scored_passages_log) == 1


def test_lazy_model_loaders_are_thread_safe(monkeypatch: pytest.MonkeyPatch):
    emb_init_count = 0
    rr_init_count = 0

    class DummyBGEM3:
        def __init__(self, *args, **kwargs):
            nonlocal emb_init_count
            time.sleep(0.05)
            emb_init_count += 1

    class DummyReranker:
        def __init__(self, *args, **kwargs):
            nonlocal rr_init_count
            time.sleep(0.05)
            rr_init_count += 1

    fake_pkg = types.ModuleType("FlagEmbedding")
    fake_pkg.BGEM3FlagModel = DummyBGEM3
    fake_pkg.FlagReranker = DummyReranker
    monkeypatch.setitem(sys.modules, "FlagEmbedding", fake_pkg)

    embedder = BGEEmbedder(settings=Settings(model_device="cpu", model_use_fp16=False))
    reranker = BGEReranker(settings=Settings(model_device="cpu", model_use_fp16=False))

    barrier = threading.Barrier(6)
    emb_results: list[object] = []
    rr_results: list[object] = []

    def worker():
        barrier.wait()
        emb_results.append(embedder._load())
        rr_results.append(reranker._load())

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert emb_init_count == 1
    assert rr_init_count == 1
    assert len({id(obj) for obj in emb_results}) == 1
    assert len({id(obj) for obj in rr_results}) == 1


def test_sse_streaming_and_fast_detailed_answer_modes(tmp_path: Path):
    import json

    class StreamingSpyLLM(FakeLLMClient):
        def __init__(self):
            self.calls: list[dict] = []

        def chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
        ) -> str:
            self.calls.append(
                {"method": "chat", "system_prompt": system_prompt, "max_tokens": max_tokens}
            )
            return super().chat(system_prompt, user_prompt, temperature)

        def stream_chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
        ):
            self.calls.append(
                {
                    "method": "stream_chat",
                    "system_prompt": system_prompt,
                    "max_tokens": max_tokens,
                }
            )
            yield "### 一、直接结论\n"
            yield "首选 **珠光护手** [1]。\n"

    sub = tmp_path / "sse"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'sse.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_sse_test",
        embedding_dim=1024,
        rerank_score_threshold=0.2,
    )
    llm = StreamingSpyLLM()
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=llm,
    )

    sample_md = (
        "# 拉克丝海克斯攻略\n\n## 拉克丝\n\n"
        "珠光护手让拉克丝QER技能暴击，尤里卡提供高额技能急速。"
    ).encode("utf-8")

    def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []
        for block in raw_text.strip().split("\n\n"):
            if not block.strip():
                continue
            ev_name = ""
            data_str = ""
            for line in block.splitlines():
                if line.startswith("event:"):
                    ev_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
            if ev_name and data_str:
                events.append((ev_name, json.loads(data_str)))
        return events

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/documents/upload",
                files={"file": ("lux.md", sample_md, "text/markdown")},
            ).status_code
            == 200
        )

        # 1. Fast mode via SSE stream
        res_fast = client.post(
            "/api/chat/ask-stream",
            json={"query": "拉克丝刷出珠光护手和尤里卡怎么选？", "answer_mode": "fast"},
        )
        assert res_fast.status_code == 200
        assert res_fast.headers["content-type"].startswith("text/event-stream")
        fast_events = _parse_sse(res_fast.text)
        ev_names = [name for name, _ in fast_events]
        assert "stage" in ev_names
        assert "citations" in ev_names
        assert ev_names.count("delta") == 2
        assert ev_names[-1] == "done"

        done_payload = fast_events[-1][1]
        assert done_payload["answer_mode"] == "fast"
        assert done_payload["route_decision"] in ("answered", "retried_and_answered")
        assert done_payload["final_answer"] == "### 一、直接结论\n首选 **珠光护手** [1]。"
        assert done_payload["trace_id"]

        stream_calls = [c for c in llm.calls if c["method"] == "stream_chat"]
        assert len(stream_calls) == 1
        assert "实战速览顾问" in stream_calls[0]["system_prompt"]
        assert stream_calls[0]["max_tokens"] == 2048

        # 2. Detailed mode via /api/chat/ask
        res_det = client.post(
            "/api/chat/ask",
            json={"query": "拉克丝刷出珠光护手和尤里卡怎么选？", "answer_mode": "detailed"},
        )
        assert res_det.status_code == 200
        assert res_det.json()["answer_mode"] == "detailed"
        det_calls = [c for c in llm.calls if c["method"] == "chat" and "资深攻略顾问" in c["system_prompt"]]
        assert len(det_calls) == 1
        assert det_calls[0]["max_tokens"] is None

        # 3. Fallback path via SSE stream
        res_fb = client.post(
            "/api/chat/ask-stream",
            json={"query": "完全不存在的星际战舰问题", "answer_mode": "fast"},
        )
        assert res_fb.status_code == 200
        fb_events = _parse_sse(res_fb.text)
        assert fb_events[-1][0] == "done"
        assert fb_events[-1][1]["route_decision"] == "fallback_no_evidence"
        assert fb_events[-1][1]["citations"] == []

        with app.state.services.session_factory() as db:
            assert db.scalar(select(func.count(QueryTrace.id))) == 3


def test_dictionary_pinyin_remote_sync_override_and_csv_import(tmp_path: Path):
    sub = tmp_path / "dict_test"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'dict.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_dict_test",
        embedding_dim=1024,
    )
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
    )

    with TestClient(app) as client:
        # 1. Startup auto-seeded dictionary & pinyin initial search works
        summary = client.get("/api/dictionary/summary")
        assert summary.status_code == 200
        assert summary.json()["champions"] >= 10
        assert summary.json()["augments"] >= 10
        assert summary.json()["stats"] >= 5

        py_search = client.get("/api/dictionary/augments", params={"q": "zghs"})
        assert py_search.status_code == 200
        augs = py_search.json()["augments"]
        assert any(a["name_zh"] == "珠光护手" and a["pinyin_initials"] == "zghs" for a in augs)

        # 2. Custom override augment is protected during remote sync
        up_res = client.post(
            "/api/dictionary/augments",
            json={
                "id": "jeweled_gauntlet",
                "name_zh": "珠光护手",
                "name_en": "Jeweled Gauntlet",
                "rarity": "prismatic",
                "description_zh": "手动覆写测试：技能暴击造成145%伤害。",
                "aliases": ["宝石手套"],
                "tags": ["技能暴击"],
                "patch_version": "26.25",
            },
        )
        assert up_res.status_code == 200
        assert up_res.json()["is_custom_override"] is True

        # 3. Remote sync via MockTransport verifies Tencent title/name swap & override protection
        def mock_handler(req: httpx.Request) -> httpx.Response:
            u = str(req.url)
            if "hero_list.js" in u:
                return httpx.Response(
                    200,
                    json={
                        "hero": [
                            {
                                "heroId": "1",
                                "name": "黑暗之女",
                                "alias": "Annie",
                                "title": "安妮",
                                "roles": ["mage"],
                            }
                        ]
                    },
                )
            if "items.js" in u:
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "itemId": "1001",
                                "name": "鞋子",
                                "total": "300",
                                "brawl_mode_desc": "25移动速度",
                                "types": ["Boots"],
                            }
                        ]
                    },
                )
            if "arammayhem.com" in u:
                return httpx.Response(
                    200,
                    json={
                        "patch": "26.24",
                        "champions": [
                            {
                                "championId": "Annie",
                                "name": {"en": "Annie", "zh-CN": "黑暗之女"},
                                "title": {"zh-CN": "安妮"},
                                "tier": "S",
                                "winRate": "54.20%",
                            }
                        ],
                        "augments": [
                            {
                                "id": "jeweled_gauntlet",
                                "name": {"en": "Jeweled Gauntlet", "zh-CN": "珠光护手"},
                                "rarity": "prismatic",
                                "description": {"zh-CN": "远程默认描述不应覆盖手动覆写"},
                            },
                            {
                                "id": "test_nova",
                                "name": {"en": "Test Nova", "zh-CN": "测试新星"},
                                "rarity": "gold",
                                "description": {"zh-CN": "[stat:ap]法强[/stat]提升50点。"},
                            },
                        ],
                        "synergySets": [
                            {
                                "id": "archmage",
                                "name": {"en": "Archmage", "zh-CN": "大法师"},
                                "augments": ["Test Nova"],
                            }
                        ],
                        "combos": [
                            {
                                "championId": "Annie",
                                "augmentIds": ["test_nova"],
                                "tier": "S+",
                                "desc": {"zh-CN": "安妮配测试新星爆发极高"},
                            }
                        ],
                    },
                )
            if "cherry-augments.json" in u:
                return httpx.Response(
                    200,
                    json=[{"augmentNameId": "ARAM_TestNova", "nameTRA": "测试新星"}],
                )
            return httpx.Response(404)

        with app.state.services.session_factory() as db:
            sync_res = app.state.services.dictionary_sync.sync_from_remote(
                db,
                overwrite_custom=False,
                transport=httpx.MockTransport(mock_handler),
                save_snapshot=True,
            )
            assert sync_res["patch_version"] == "26.24"
            assert app.state.services.dictionary_sync.snapshot_path.is_file()

        # Verify Tencent title/name mapping: Annie -> name_zh="安妮", title_zh="黑暗之女"
        champ_res = client.get("/api/dictionary/champions", params={"q": "an"})
        assert champ_res.status_code == 200
        annie = next(c for c in champ_res.json()["champions"] if c["id"] == "Annie")
        assert annie["name_zh"] == "安妮"
        assert annie["title_zh"] == "黑暗之女"
        assert annie["aram_win_rate"] == 54.2

        # Verify custom override preserved & markup cleaned + api_name enriched on new augment
        jg = next(a for a in client.get("/api/dictionary/augments", params={"q": "珠光护手"}).json()["augments"] if a["id"] == "jeweled_gauntlet")
        assert "手动覆写测试" in jg["description_zh"]
        nova = next(a for a in client.get("/api/dictionary/augments", params={"q": "csxx"}).json()["augments"] if a["id"] == "test_nova")
        assert nova["description_zh"] == "法强提升50点。"
        assert nova["api_name"] == "ARAM_TestNova"
        assert "大法师" in nova["tags"]

        # 4. CSV batch import of hero_augment_stats
        csv_body = (
            "champion,augment,tier,win_rate,pick_rate,synergy_note\n"
            "安妮,测试新星,S+,60.1,11.2,导入覆盖胜率测试\n"
        )
        imp_res = client.post(
            "/api/dictionary/stats/import",
            json={"format": "csv", "csv_text": csv_body, "patch_version": "26.25"},
        )
        assert imp_res.status_code == 200
        assert imp_res.json()["imported"] == 1
        stats_res = client.get("/api/dictionary/stats", params={"champion": "安妮"})
        assert stats_res.status_code == 200
        assert any(s["win_rate"] == 60.1 and s["source"] == "import" for s in stats_res.json()["stats"])


def test_entity_tagging_patch_boost_and_three_engine_fusion(tmp_path: Path):
    class PromptCaptureLLM(FakeLLMClient):
        def __init__(self):
            self.last_advice_prompt = ""

        def chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
        ) -> str:
            if "官方结构化字典" in user_prompt:
                self.last_advice_prompt = user_prompt
            return super().chat(system_prompt, user_prompt, temperature)

    sub = tmp_path / "three_engine"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'te.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_te_test",
        embedding_dim=1024,
        rerank_score_threshold=0.35,
    )
    llm = PromptCaptureLLM()
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=llm,
    )

    old_doc = "# 拉克丝旧版攻略\n\n## 拉克丝\n\n拉克丝刷出珠光护手和尤里卡优先珠光护手。".encode("utf-8")
    new_doc = "# 拉克丝新版攻略\n\n## 拉克丝\n\n拉克丝刷出珠光护手和尤里卡优先珠光护手！".encode("utf-8")

    with TestClient(app) as client:
        r_old = client.post(
            "/api/documents/upload",
            files={"file": ("lux_old.md", old_doc, "text/markdown")},
            data={"patch_version": "16.10"},
        )
        assert r_old.status_code == 200
        assert r_old.json()["patch_version"] == "16.10"
        assert "Lux" in r_old.json()["hero_tags"]
        assert "jeweled_gauntlet" in r_old.json()["augment_tags"]

        r_new = client.post(
            "/api/documents/upload",
            files={"file": ("lux_new.md", new_doc, "text/markdown")},
            data={"patch_version": "26.24"},
        )
        assert r_new.status_code == 200
        assert r_new.json()["patch_version"] == "26.24"

        # 1. Newer patch (26.24) must outrank older patch (16.10) & prompt must fuse official + stats + RAG
        res_lux = client.post(
            "/api/chat/ask",
            json={"query": "光辉刷出珠光护手和尤里卡选哪个？"},
        )
        assert res_lux.status_code == 200
        body = res_lux.json()
        assert body["route_decision"] == "answered"
        assert "Lux" in body["trace"]["detected_heroes"]
        assert "jeweled_gauntlet" in body["trace"]["detected_augments"]
        reranked = body["trace"]["reranked_parents"]
        assert reranked[0]["patch_version"] == "26.24"
        assert "【一、官方结构化字典与统计梯度基准】" in llm.last_advice_prompt
        assert "【二、知识库社区攻略参考证据】" in llm.last_advice_prompt

        # 2. Cold hero (艾翁) with ZERO RAG articles still gets structured_grounded answer from official dictionary + stats
        res_cold = client.post(
            "/api/chat/ask",
            json={"query": "艾翁刷出全心为你和坚若磐石选哪个？"},
        )
        assert res_cold.status_code == 200
        cold_body = res_cold.json()
        assert cold_body["route_decision"] == "structured_grounded"
        assert cold_body["citations"] == []
        assert "Ivern" in cold_body["trace"]["detected_heroes"]
        assert "all_for_you" in cold_body["trace"]["detected_augments"]
        assert "全心为你" in llm.last_advice_prompt

        # 3. Unrelated non-LoL query still falls back safely
        res_fb = client.post(
            "/api/chat/ask",
            json={"query": "相对论与广义麦克斯韦方程组推导"},
        )
        assert res_fb.status_code == 200
        assert res_fb.json()["route_decision"] == "fallback_no_evidence"


def test_phase2_fast_slow_model_routing_and_50ms_augment_cards(tmp_path: Path):
    import json

    class ModelTrackingLLM(FakeLLMClient):
        def __init__(self):
            self.calls: list[dict] = []

        def chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
            model: str | None = None,
        ) -> str:
            self.calls.append(
                {
                    "method": "chat",
                    "model": model,
                    "max_tokens": max_tokens,
                    "system_prompt": system_prompt,
                    "user_prompt": user_prompt,
                }
            )
            return super().chat(system_prompt, user_prompt, temperature)

        def stream_chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
            model: str | None = None,
        ):
            self.calls.append(
                {
                    "method": "stream_chat",
                    "model": model,
                    "max_tokens": max_tokens,
                    "system_prompt": system_prompt,
                }
            )
            yield "### 一、直接结论\n"
            yield "推荐 **珠光护手** [1]。\n"

    def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []
        for block in raw_text.strip().split("\n\n"):
            if not block.strip():
                continue
            ev_name = ""
            data_str = ""
            for line in block.splitlines():
                if line.startswith("event:"):
                    ev_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
            if ev_name and data_str:
                events.append((ev_name, json.loads(data_str)))
        return events

    sub = tmp_path / "phase2_routing"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'routing.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_routing_test",
        embedding_dim=1024,
        rerank_score_threshold=0.2,
        llm_model="qwen-max",
        llm_fast_model="qwen-turbo",
    )
    llm = ModelTrackingLLM()
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=llm,
    )

    sample_md = (
        "# 拉克丝与心之钢攻略\n\n## 拉克丝\n\n"
        "珠光护手让拉克丝技能暴击，尤里卡提供极高技能急速。\n\n"
        "## 心之钢\n\n大乱斗切忌盲目裸心之钢。"
    ).encode("utf-8")

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["models"]["llm_model"] == "qwen-max"
        assert health.json()["models"]["llm_fast_model"] == "qwen-turbo"

        assert (
            client.post(
                "/api/documents/upload",
                files={"file": ("lux.md", sample_md, "text/markdown")},
            ).status_code
            == 200
        )

        # 1. Fast SSE stream: augment_cards arrives before citations/delta, skips LLM query rewrite, uses fast model
        res_fast = client.post(
            "/api/chat/ask-stream",
            json={"query": "拉克丝刷出珠光护手和尤里卡怎么选？", "answer_mode": "fast"},
        )
        assert res_fast.status_code == 200
        events = _parse_sse(res_fast.text)
        ev_names = [e[0] for e in events]
        assert "augment_cards" in ev_names
        assert ev_names.index("augment_cards") < ev_names.index("citations")
        assert ev_names.index("augment_cards") < ev_names.index("delta")

        cards_payload = next(p for name, p in events if name == "augment_cards")
        assert cards_payload["hero"]["id"] == "Lux"
        assert len(cards_payload["cards"]) == 2
        assert cards_payload["cards"][0].get("recommended") is True

        done_payload = events[-1][1]
        assert done_payload["trace"]["rewritten_queries"][0]["method"] == "structured_entities_direct"
        # Zero rewrite LLM calls + 1 fast-model stream_chat call
        assert len(llm.calls) == 1
        assert llm.calls[0]["method"] == "stream_chat"
        assert llm.calls[0]["model"] == "qwen-turbo"
        assert llm.calls[0]["max_tokens"] == 2048

        # 2. Detailed mode uses strong llm_model (qwen-max)
        llm.calls.clear()
        res_det = client.post(
            "/api/chat/ask",
            json={"query": "拉克丝刷出珠光护手和尤里卡怎么选？", "answer_mode": "detailed"},
        )
        assert res_det.status_code == 200
        assert len(llm.calls) == 1
        assert llm.calls[0]["method"] == "chat"
        assert llm.calls[0]["model"] == "qwen-max"
        assert llm.calls[0]["max_tokens"] is None

        # 3. Free-text query without both hero+augment falls back to fast model for query rewrite
        llm.calls.clear()
        res_free = client.post(
            "/api/chat/ask",
            json={"query": "海克斯大乱斗为什么不要盲目裸心之钢？", "answer_mode": "detailed"},
        )
        assert res_free.status_code == 200
        assert len(llm.calls) >= 2
        assert llm.calls[0]["model"] == "qwen-turbo"  # analyze_query rewrite uses fast model
        assert llm.calls[-1]["model"] == "qwen-max"   # detailed advice uses strong model


def test_phase2_two_level_answer_cache_and_invalidation(tmp_path: Path):
    class CountingLLM(FakeLLMClient):
        def __init__(self):
            self.call_count = 0

        def chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
            model: str | None = None,
        ) -> str:
            self.call_count += 1
            return super().chat(system_prompt, user_prompt, temperature)

        def stream_chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
            model: str | None = None,
        ):
            self.call_count += 1
            yield f"缓存测试回答 #{self.call_count} [1]。"

    sub = tmp_path / "phase2_cache"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'cache.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_cache_test",
        embedding_dim=1024,
        rerank_score_threshold=0.2,
        answer_cache_enabled=True,
    )
    llm = CountingLLM()
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=llm,
    )

    sample_md = (
        "# 拉克丝海克斯攻略\n\n## 拉克丝\n\n"
        "拉克丝刷出珠光护手和尤里卡时优先珠光护手。"
    ).encode("utf-8")

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/documents/upload",
                files={"file": ("lux.md", sample_md, "text/markdown")},
            ).status_code
            == 200
        )

        # 1. First structured request -> cache miss -> LLM called once
        r1 = client.post(
            "/api/chat/ask",
            json={
                "hero": "拉克丝",
                "candidates": ["珠光护手", "尤里卡"],
                "answer_mode": "fast",
            },
        )
        assert r1.status_code == 200
        assert r1.json()["cache_hit"] is False
        assert llm.call_count == 1

        # 2. Reordered candidates + hero alias ("光辉") -> L1 memory cache hit, 0 LLM calls
        r2 = client.post(
            "/api/chat/ask",
            json={
                "hero": "光辉",
                "candidates": ["尤里卡", "珠光护手"],
                "answer_mode": "fast",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["cache_hit"] is True
        assert r2.json()["cache_level"] == "memory"
        assert llm.call_count == 1

        # 3. Evict L1 LRU -> hits L2 DB (postgres/sqlite) cache, still 0 new LLM calls
        app.state.services.answer_cache._lru.clear()
        r3 = client.post(
            "/api/chat/ask",
            json={
                "hero": "拉克丝",
                "candidates": ["珠光护手", "尤里卡"],
                "answer_mode": "fast",
            },
        )
        assert r3.status_code == 200
        assert r3.json()["cache_hit"] is True
        assert r3.json()["cache_level"] == "postgres"
        assert llm.call_count == 1

        # 4. force_refresh=True bypasses cache and recomputes
        r4 = client.post(
            "/api/chat/ask",
            json={
                "hero": "拉克丝",
                "candidates": ["珠光护手", "尤里卡"],
                "answer_mode": "fast",
                "force_refresh": True,
            },
        )
        assert r4.status_code == 200
        assert r4.json()["cache_hit"] is False
        assert llm.call_count == 2

        # 5. fallback_no_evidence must never be cached
        fb1 = client.post("/api/chat/ask", json={"query": "完全无关的量子力学公式推导"})
        fb2 = client.post("/api/chat/ask", json={"query": "完全无关的量子力学公式推导"})
        assert fb1.json()["route_decision"] == "fallback_no_evidence"
        assert fb1.json()["cache_hit"] is False
        assert fb2.json()["cache_hit"] is False

        # 6. Cache stats endpoint & automatic invalidation on dictionary augment override
        stats = client.get("/api/chat/cache/stats").json()
        assert stats["enabled"] is True
        assert stats["memory_entries"] >= 1
        assert stats["persisted_entries"] >= 1

        assert (
            client.post(
                "/api/dictionary/augments",
                json={
                    "id": "jeweled_gauntlet",
                    "name_zh": "珠光护手",
                    "rarity": "prismatic",
                    "description_zh": "更新数值触发缓存自动失效。",
                },
            ).status_code
            == 200
        )
        stats_after = client.get("/api/chat/cache/stats").json()
        assert stats_after["persisted_entries"] == 0
        assert stats_after["memory_entries"] == 0

        # 7. Manual cache clear endpoint works cleanly
        del_res = client.delete("/api/chat/cache")
        assert del_res.status_code == 200
        assert del_res.json()["cleared"] == 0


def test_phase3_ocr_augments_fuzzy_matching_and_match_context(tmp_path: Path):
    class ContextCaptureLLM(FakeLLMClient):
        def __init__(self):
            self.last_prompt = ""

        def chat(
            self,
            system_prompt: str,
            user_prompt: str,
            temperature: float = 0.2,
            max_tokens: int | None = None,
            model: str | None = None,
        ) -> str:
            if "本局对局上下文" in user_prompt or "官方结构化字典" in user_prompt:
                self.last_prompt = user_prompt
            return super().chat(system_prompt, user_prompt, temperature)

    def fake_ocr(_image_bytes: bytes) -> str:
        # Simulate minor RapidOCR typos: 珠光护平 -> 珠光护手, 你模不到 -> 你摸不到
        return "拉克丝 请选择强化符文\n珠光护平\n尤里卡\n你模不到\n刷新"

    sub = tmp_path / "phase3_ocr"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'ocr.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_ocr_test",
        embedding_dim=1024,
        rerank_score_threshold=0.2,
    )
    llm = ContextCaptureLLM()
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=llm,
        ocr_reader=fake_ocr,
    )

    with TestClient(app) as client:
        # 1. Valid screenshot upload -> exact + fuzzy match 3 augments + detect hero
        res_ocr = client.post(
            "/api/chat/ocr-augments",
            files={"file": ("pick.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert res_ocr.status_code == 200
        body = res_ocr.json()
        names = [c["name_zh"] for c in body["candidates"]]
        assert len(names) == 3
        assert set(names) == {"珠光护手", "尤里卡", "你摸不到"}
        assert body["detected_hero"]["id"] == "Lux"
        eureka = next(c for c in body["candidates"] if c["name_zh"] == "尤里卡")
        jg = next(c for c in body["candidates"] if c["name_zh"] == "珠光护手")
        assert eureka["confidence"] == 1.0
        assert 0.66 <= jg["confidence"] < 1.0

        # 2. Invalid non-image file rejected with 400
        res_bad = client.post(
            "/api/chat/ocr-augments",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert res_bad.status_code == 400

        # 3. Structured ask with owned_augments + enemy_profile injects match context into prompt
        res_ask = client.post(
            "/api/chat/ask",
            json={
                "hero": "拉克丝",
                "candidates": ["珠光护手", "尤里卡", "你摸不到"],
                "owned_augments": ["由心及物"],
                "enemy_profile": "敌方多坦克/心之钢、敌方多回复/吸血",
                "answer_mode": "fast",
            },
        )
        assert res_ask.status_code == 200
        assert "【本局对局上下文】" in llm.last_prompt
        assert "由心及物" in llm.last_prompt
        assert "敌方多坦克/心之钢" in llm.last_prompt


def test_phase4_live_client_sync_enemy_profiling_and_lan_info(tmp_path: Path):
    from app.live_client.service import LiveClientService

    # 1. Mock in-game 2999 Live Client Data payload (active player = Lux; enemies include Heartsteel tanks + healers)
    mock_payload = {
        "activePlayer": {"riotId": "Summoner#CN1", "riotIdGameName": "Summoner"},
        "gameData": {"gameMode": "ARAM", "gameTime": 332.5},
        "allPlayers": [
            {
                "riotId": "Summoner#CN1",
                "team": "ORDER",
                "championName": "拉克丝",
                "rawChampionName": "game_character_displayname_Lux",
                "level": 9,
                "scores": {"kills": 5, "deaths": 2, "assists": 10},
                "items": [{"itemID": 6655, "displayName": "卢登的伙伴", "count": 1}],
            },
            {
                "riotId": "Enemy1#CN1",
                "team": "CHAOS",
                "championName": "赛恩",
                "rawChampionName": "game_character_displayname_Sion",
                "level": 9,
                "scores": {"kills": 1, "deaths": 4, "assists": 6},
                "items": [{"itemID": 3084, "displayName": "心之钢", "count": 1}],
            },
            {
                "riotId": "Enemy2#CN1",
                "team": "CHAOS",
                "championName": "盖伦",
                "rawChampionName": "game_character_displayname_Garen",
                "level": 9,
                "scores": {"kills": 3, "deaths": 3, "assists": 4},
                "items": [{"itemID": 3084, "displayName": "心之钢", "count": 1}],
            },
            {
                "riotId": "Enemy3#CN1",
                "team": "CHAOS",
                "championName": "索拉卡",
                "rawChampionName": "game_character_displayname_Soraka",
                "level": 8,
                "scores": {"kills": 0, "deaths": 2, "assists": 12},
                "items": [{"itemID": 6617, "displayName": "月石再生器", "count": 1}],
            },
        ],
    }

    in_game_transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=mock_payload))
    sub = tmp_path / "phase4_live"
    settings = Settings(
        project_root=sub,
        database_url=f"sqlite:///{(sub / 'live.db').as_posix()}",
        qdrant_mode="memory",
        qdrant_collection="hextech_live_test",
        embedding_dim=1024,
    )
    app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
        live_client=LiveClientService(transport=in_game_transport),
    )

    with TestClient(app) as client:
        res = client.get("/api/live/status")
        assert res.status_code == 200
        body = res.json()
        assert body["in_game"] is True
        assert body["game_mode"] == "ARAM"
        assert body["game_time_sec"] == 332
        assert body["active_hero"]["champion_id"] == "Lux"
        assert body["active_hero"]["champion_name"] == "拉克丝"
        assert len(body["allies"]) == 1
        assert len(body["enemies"]) == 3
        assert "敌方多坦克/心之钢" in body["enemy_tags"]
        assert "敌方多回复/吸血" in body["enemy_tags"]

        # 2. LAN second-screen info endpoint returns valid structure
        lan_res = client.get("/api/live/lan-info")
        assert lan_res.status_code == 200
        lan = lan_res.json()
        assert isinstance(lan["urls"], list)
        assert "--host 0.0.0.0" in lan["bind_hint"]

    # 3. Offline / not-in-game connection error gracefully returns in_game=False (never 500)
    def _raise_connect(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    offline_app = create_app(
        settings=settings,
        qdrant_store=QdrantStore(settings=settings),
        embedder=DeterministicEmbedder(dim=1024),
        reranker=LexicalOverlapReranker(),
        llm_client=FakeLLMClient(),
        live_client=LiveClientService(transport=httpx.MockTransport(_raise_connect)),
    )
    with TestClient(offline_app) as client:
        off_res = client.get("/api/live/status")
        assert off_res.status_code == 200
        assert off_res.json()["in_game"] is False
