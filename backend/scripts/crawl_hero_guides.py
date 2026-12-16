from __future__ import annotations

import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import trafilatura
from lxml import html as lhtml
from sqlalchemy import select

# Allow running directly via `python scripts/crawl_hero_guides.py`
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache.answer_cache import AnswerCacheService
from app.config import get_settings
from app.db.models import Champion
from app.db.qdrant_store import QdrantStore
from app.db.session import build_engine_and_session_factory, ensure_schema_upgrades
from app.dictionary.entity_tagger import EntityTagger
from app.ingestion.indexer import ChunkParams, DocumentIndexer
from app.models.bge_embedder import BGEEmbedder

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("crawl_hero_guides")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

ROLE_BUCKETS = [
    ("mage", "法师", "guide_01_法师英雄海克斯大乱斗全攻略.md", "海克斯大乱斗法师英雄全攻略（强化符文、出装与技能加点）"),
    ("marksman", "射手", "guide_02_射手英雄海克斯大乱斗全攻略.md", "海克斯大乱斗射手英雄全攻略（强化符文、出装与技能加点）"),
    ("fighter", "战士", "guide_03_战士英雄海克斯大乱斗全攻略.md", "海克斯大乱斗战士英雄全攻略（强化符文、出装与技能加点）"),
    ("tank", "坦克", "guide_04_坦克英雄海克斯大乱斗全攻略.md", "海克斯大乱斗坦克英雄全攻略（强化符文、出装与技能加点）"),
    ("assassin", "刺客", "guide_05_刺客英雄海克斯大乱斗全攻略.md", "海克斯大乱斗刺客英雄全攻略（强化符文、出装与技能加点）"),
    ("support", "辅助", "guide_06_辅助英雄海克斯大乱斗全攻略.md", "海克斯大乱斗辅助英雄全攻略（强化符文、出装与技能加点）"),
]

AUGMENT_SET_SLUGS = [
    "archmage",
    "dive-bomb-set",
    "firecracker-set",
    "fully-automated",
    "high-roller",
    "make-it-rain",
    "snowday",
    "stackosaurus-rex",
    "wee-woo-wee-woo",
]


def _clean_tokens(node) -> list[str]:
    """Extract clean visible text & img alt tokens from an lxml node, excluding comments/scripts/styles."""
    out: list[str] = []
    for elem in node.iter():
        # Skip HtmlComment / ProcessingInstruction nodes (whose .tag is a callable, not str)
        if not isinstance(elem.tag, str) or elem.tag in ("script", "style", "noscript", "svg"):
            continue
        if elem.tag == "img":
            alt = (elem.get("alt") or "").strip()
            if alt:
                out.append(alt)
        if elem.text and elem.text.strip():
            t = elem.text.strip()
            if "astro-island" not in t and "IntersectionObserver" not in t and "JavaScript" not in t:
                out.append(t)
        if elem.tail and elem.tail.strip():
            out.append(elem.tail.strip())
    return out


def _dedup_consecutive(tokens: list[str]) -> list[str]:
    res: list[str] = []
    for t in tokens:
        if not res or res[-1] != t:
            res.append(t)
    return res


def _parse_augment_tier_section(tokens: list[str]) -> dict[str, list[str]]:
    """Parse 棱彩/金色/白银强化符文 items with tier and pick rate."""
    buckets: dict[str, list[str]] = {"棱彩强化符文": [], "金色强化符文": [], "白银强化符文": []}
    current_bucket: str | None = None
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in buckets:
            current_bucket = tok
            i += 1
            continue
        if current_bucket is not None:
            # Pattern: <Name>, <Tier · #rank>, [总榜 ...], 登场率:, <pct>
            if i + 1 < n and re.match(r"^[SABCD][+-]?\s*·\s*#\d+$", tokens[i + 1]):
                name = tok
                tier_rank = tokens[i + 1]
                pick_rate = ""
                j = i + 2
                while j < min(i + 6, n):
                    if tokens[j] == "登场率:" and j + 1 < n:
                        pick_rate = tokens[j + 1]
                        j += 2
                        break
                    j += 1
                entry = f"{name}（{tier_rank}" + (f"，登场率 {pick_rate}" if pick_rate else "") + "）"
                if entry not in buckets[current_bucket]:
                    buckets[current_bucket].append(entry)
                i = j
                continue
        i += 1
    return buckets


def _parse_item_rows(tokens: list[str], title_prefix: str, limit: int = 3) -> list[str]:
    """Parse item sequences like '卢登的回声 › 影焰 › 灭世者的死亡之帽 登场率 14.41% 胜率 48.98%'."""
    rows: list[str] = []
    cur_items: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in (title_prefix, "›", "数据日期:") or re.match(r"^\d{4}-\d{2}-\d{2}$", tok):
            i += 1
            continue
        if tok == "登场率" and i + 3 < n and tokens[i + 2] == "胜率":
            pick = tokens[i + 1]
            win = tokens[i + 3]
            if cur_items:
                rows.append(f"{' + '.join(cur_items)}（胜率 {win}，登场率 {pick}）")
                cur_items = []
                if len(rows) >= limit:
                    break
            i += 4
            continue
        if not re.match(r"^\d+(\.\d+)?%$", tok):
            cur_items.append(tok)
        i += 1
    return rows


def _parse_skill_orders(tokens: list[str], limit: int = 2) -> list[str]:
    orders: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if re.match(r"^[QWE]>[QWE]>[QWE]$", tok):
            pick, win = "", ""
            if i + 4 < n and tokens[i + 1] == "登场率" and tokens[i + 3] == "胜率":
                pick = tokens[i + 2]
                win = tokens[i + 4]
                i += 5
            else:
                i += 1
            orders.append(f"{tok}（胜率 {win}，登场率 {pick}）" if win else tok)
            if len(orders) >= limit:
                break
            continue
        i += 1
    return orders


def _parse_combos(tokens: list[str]) -> list[str]:
    combos: list[str] = []
    for i, tok in enumerate(tokens):
        if tok.endswith("组合") and i > 0 and len(tok) > 2:
            name = tok[:-2].strip()
            if not name or name.startswith("查看") or name == "提交" or re.match(r"^\d+\s*个$", name):
                continue
            tier = tokens[i + 1] if i + 1 < len(tokens) and re.match(r"^[SABCD][+-]?$", tokens[i + 1]) else ""
            desc = ""
            for j in range(i + 1, min(i + 5, len(tokens))):
                cand = tokens[j]
                if (
                    len(cand) >= 4
                    and "JavaScript" not in cand
                    and cand not in ("强力", "推荐", "一般", "避坑", "查看全部")
                    and not re.match(r"^[SABCD][+-]?$", cand)
                ):
                    desc = cand
                    break
            text = f"{name}" + (f" [{tier}]" if tier else "") + (f"：{desc}" if desc else "")
            if text not in combos:
                combos.append(text)
    return combos[:5]


def _parse_best_allies(tokens: list[str], limit: int = 5) -> list[str]:
    allies: list[str] = []
    for i, tok in enumerate(tokens):
        if tok == "胜率" and i > 0 and i + 1 < len(tokens):
            win = tokens[i + 1]
            if not re.match(r"^\d+(\.\d+)?%$", win):
                continue
            # Walk backward past pick-rate percentage and label to find the ally champion name
            name = ""
            for j in range(i - 1, max(-1, i - 5), -1):
                cand = tokens[j]
                if (
                    cand not in ("最佳英雄搭档", "数据日期", "登场率", "胜率")
                    and not re.match(r"^\d+(\.\d+)?%$", cand)
                    and not re.match(r"^\d{4}-\d{2}-\d{2}$", cand)
                ):
                    name = cand
                    break
            if name:
                entry = f"{name}（双排胜率 {win}）"
                if entry not in allies:
                    allies.append(entry)
                if len(allies) >= limit:
                    break
    return allies


def parse_champion_page(
    champ: dict[str, Any],
    html_text: str,
) -> str | None:
    doc = lhtml.fromstring(html_text)
    sections = doc.xpath("//section")
    if not sections:
        return None

    summary_line = ""
    aug_buckets: dict[str, list[str]] = {"棱彩强化符文": [], "金色强化符文": [], "白银强化符文": []}
    combos: list[str] = []
    skills: list[str] = []
    starters: list[str] = []
    boots: list[str] = []
    cores: list[str] = []
    other_items: list[str] = []
    allies: list[str] = []

    for sec in sections:
        tokens = _dedup_consecutive(_clean_tokens(sec))
        if not tokens:
            continue
        joined = " ".join(tokens[:12])
        if "补丁：" in " ".join(tokens) and not summary_line:
            for t in tokens:
                if "海克斯大乱斗" in t and "胜率" in t:
                    summary_line = t
                    break
        elif "最佳强化符文" in joined:
            aug_buckets = _parse_augment_tier_section(tokens)
        elif "强化组合" in joined and not combos:
            combos = _parse_combos(tokens)
        elif tokens[0] == "技能主升顺序":
            skills = _parse_skill_orders(tokens)
        elif tokens[0] == "出门装":
            starters = _parse_item_rows(tokens, "出门装", limit=3)
        elif tokens[0] == "鞋子":
            boots = _parse_item_rows(tokens, "鞋子", limit=2)
        elif tokens[0] == "核心出装":
            cores = _parse_item_rows(tokens, "核心出装", limit=4)
        elif tokens[0] == "其他成装":
            other_items = _parse_item_rows(tokens, "其他成装", limit=4)
        elif tokens[0] == "最佳英雄搭档":
            allies = _parse_best_allies(tokens, limit=5)

    if not any(aug_buckets.values()) and not cores:
        return None

    name_zh = champ["name_zh"]
    title_zh = champ["title_zh"]
    header = f"## {name_zh}（{title_zh} / {champ['id']}）" if title_zh and title_zh != name_zh else f"## {name_zh}（{champ['id']}）"

    lines = [header, ""]
    if summary_line:
        lines.append(f"- **版本强度概览**：{summary_line}")
    elif champ.get("aram_tier") or champ.get("aram_win_rate"):
        lines.append(
            f"- **版本强度概览**：{name_zh} 当前海克斯大乱斗梯队 {champ.get('aram_tier') or '-'}，胜率 {champ.get('aram_win_rate') or '-'}%。"
        )

    if aug_buckets["棱彩强化符文"]:
        lines.append(f"- **最佳棱彩强化符文**：{'；'.join(aug_buckets['棱彩强化符文'][:8])}")
    if aug_buckets["金色强化符文"]:
        lines.append(f"- **最佳黄金强化符文**：{'；'.join(aug_buckets['金色强化符文'][:8])}")
    if aug_buckets["白银强化符文"]:
        lines.append(f"- **最佳白银强化符文**：{'；'.join(aug_buckets['白银强化符文'][:8])}")
    if combos:
        lines.append(f"- **专属海克斯强力组合**：{'；'.join(combos)}")
    if skills:
        lines.append(f"- **技能主升顺序**：{'；'.join(skills)}")
    if starters:
        lines.append(f"- **推荐出门装**：{'；'.join(starters)}")
    if boots:
        lines.append(f"- **推荐鞋子**：{'；'.join(boots)}")
    if cores:
        lines.append(f"- **高胜率核心三件套**：{'；'.join(cores)}")
    if other_items:
        lines.append(f"- **常见后续成装**：{'；'.join(other_items)}")
    if allies:
        lines.append(f"- **最佳队友搭档**：{'；'.join(allies)}")

    lines.append("")
    return "\n".join(lines)


def _write_markdown_with_frontmatter(
    out_path: Path,
    title: str,
    source_url: str,
    patch_version: str,
    body: str,
) -> Path:
    now_iso = datetime.now(timezone.utc).isoformat()
    fm = (
        f"---\n"
        f"title: \"{title}\"\n"
        f"source_url: \"{source_url}\"\n"
        f"patch_version: \"{patch_version}\"\n"
        f"extracted_at: \"{now_iso}\"\n"
        f"---\n\n"
        f"# {title}\n\n"
    )
    out_path.write_text(fm + body.strip() + "\n", encoding="utf-8")
    return out_path


def _crawl_article(client: httpx.Client, url: str) -> str:
    resp = client.get(url)
    resp.raise_for_status()
    md = trafilatura.extract(
        resp.text,
        output_format="markdown",
        include_tables=True,
        include_formatting=True,
        favor_recall=True,
    )
    return (md or "").strip()


def main() -> None:
    t0 = time.perf_counter()
    settings = get_settings()
    settings.ensure_data_dirs()
    engine, session_factory = build_engine_and_session_factory(settings.database_url)
    ensure_schema_upgrades(engine)

    with session_factory() as db:
        champs = [
            {
                "id": c.id,
                "name_zh": c.name_zh,
                "title_zh": c.title_zh,
                "roles": list(c.roles or []),
                "aram_tier": c.aram_tier,
                "aram_win_rate": c.aram_win_rate,
                "patch_version": c.patch_version or "26.24",
            }
            for c in db.scalars(select(Champion).order_by(Champion.name_zh.asc())).all()
        ]
    logger.info("准备抓取 %d 位英雄的海克斯大乱斗专属攻略...", len(champs))

    patch_version = next((c["patch_version"] for c in champs if c.get("patch_version")), "26.24")
    out_dir = settings.extracted_urls_dir
    ingest_only = "--ingest-only" in sys.argv
    generated_files: list[Path] = []

    if ingest_only:
        generated_files = sorted(out_dir.glob("guide_*.md"))
        logger.info("--ingest-only 模式：直接使用磁盘上的 %d 篇攻略文件", len(generated_files))
        _ingest_files(generated_files, patch_version, settings, session_factory, engine, t0)
        return

    # 1. Crawl all champion build guides concurrently
    champ_sections: dict[str, str] = {}

    def _fetch_one(c: dict[str, Any]) -> tuple[str, str | None]:
        slug = c["id"].lower()
        url = f"https://arammayhem.com/zh-cn/champions/{slug}"
        try:
            with httpx.Client(timeout=18.0, follow_redirects=True, headers=HEADERS) as cli:
                resp = cli.get(url)
                if resp.status_code != 200:
                    return c["id"], None
                return c["id"], parse_champion_page(c, resp.text)
        except Exception as exc:
            logger.debug("抓取 %s 失败: %s", c["id"], exc)
            return c["id"], None

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_fetch_one, c) for c in champs]
        done_cnt = 0
        for fut in as_completed(futures):
            cid, section = fut.result()
            done_cnt += 1
            if section:
                champ_sections[cid] = section
            if done_cnt % 30 == 0 or done_cnt == len(champs):
                logger.info("英雄攻略抓取进度: %d / %d (成功 %d)", done_cnt, len(champs), len(champ_sections))

    # Group into 6 role-based guide files
    grouped: dict[str, list[str]] = {r: [] for r, _, _, _ in ROLE_BUCKETS}
    for c in champs:
        sec = champ_sections.get(c["id"])
        if not sec:
            continue
        primary_role = (c["roles"][0].lower() if c["roles"] else "fighter")
        if primary_role not in grouped:
            primary_role = "fighter"
        grouped[primary_role].append(sec)

    for role_key, role_label, filename, title in ROLE_BUCKETS:
        secs = grouped[role_key]
        if not secs:
            continue
        body = (
            f"本篇汇总海克斯大乱斗 {patch_version} 版本全部 **{len(secs)} 位{role_label}英雄** 的高胜率强化符文、"
            f"专属海克斯组合、技能加点与核心出装数据攻略。\n\n"
            + "\n".join(secs)
        )
        p = _write_markdown_with_frontmatter(
            out_dir / filename,
            title=title,
            source_url="https://arammayhem.com/zh-cn/",
            patch_version=patch_version,
            body=body,
        )
        generated_files.append(p)
        logger.info("已生成 %s (%d 位英雄, %d 字符)", p.name, len(secs), len(body))

    # 2. Crawl editorial articles, augment sets & ARAM balance table
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=HEADERS) as cli:
        editorial_targets = [
            (
                "guide_07_海克斯大乱斗4.0核心机制与版本全解.md",
                "海克斯大乱斗 4.0 核心机制与版本全解",
                "https://arammayhem.com/zh-cn/articles/aram-mayhem-4-0/",
            ),
            (
                "guide_08_海克斯大乱斗核心选牌决策指南.md",
                "海克斯大乱斗核心选牌与局势决策指南",
                "https://arammayhem.com/zh-cn/articles/aram-mayhem-headliner-decisions/",
            ),
            (
                "guide_10_大乱斗全英雄平衡性数值修正表.md",
                "海克斯大乱斗全英雄平衡性数值修正一览",
                "https://arammayhem.com/zh-cn/aram-balance/",
            ),
        ]
        for fname, title, url in editorial_targets:
            try:
                md = _crawl_article(cli, url)
                if len(md) >= 200:
                    p = _write_markdown_with_frontmatter(out_dir / fname, title, url, patch_version, md)
                    generated_files.append(p)
                    logger.info("已抓取专题文章 %s (%d 字符)", fname, len(md))
            except Exception as exc:
                logger.warning("抓取专题文章 %s 失败: %s", url, exc)

        # Merge all 9 augment synergy set pages into one comprehensive guide
        set_parts: list[str] = []
        for slug in AUGMENT_SET_SLUGS:
            url = f"https://arammayhem.com/zh-cn/augment-sets/{slug}/"
            try:
                md = _crawl_article(cli, url)
                if len(md) >= 120:
                    set_parts.append(f"## 套装羁绊：{slug}\n\n{md}")
            except Exception as exc:
                logger.debug("抓取套装 %s 失败: %s", slug, exc)
        if set_parts:
            p = _write_markdown_with_frontmatter(
                out_dir / "guide_09_海克斯大乱斗九大套装羁绊深度攻略.md",
                "海克斯大乱斗九大套装羁绊深度攻略",
                "https://arammayhem.com/zh-cn/augment-sets/",
                patch_version,
                "\n\n---\n\n".join(set_parts),
            )
            generated_files.append(p)
            logger.info("已生成套装羁绊攻略 %s (%d 套)", p.name, len(set_parts))

    _ingest_files(generated_files, patch_version, settings, session_factory, engine, t0)


def _ingest_files(generated_files: list[Path], patch_version: str, settings, session_factory, engine, t0: float) -> None:
    logger.info("准备入库 %d 篇攻略文档到 PostgreSQL + Qdrant...", len(generated_files))

    # 3. Ingest all generated files into PG + Qdrant with auto entity tagging
    qdrant_store = QdrantStore(settings=settings)
    qdrant_store.ensure_collection()
    embedder = BGEEmbedder(settings=settings)
    entity_tagger = EntityTagger()
    indexer = DocumentIndexer(
        qdrant_store=qdrant_store,
        embedder=embedder,
        settings=settings,
        entity_tagger=entity_tagger,
    )
    answer_cache = AnswerCacheService(
        session_factory=session_factory,
        enabled=settings.answer_cache_enabled,
        lru_size=settings.answer_cache_lru_size,
    )

    ingested = 0
    chunk_params = ChunkParams(
        parent_chunk_size=1200,
        parent_chunk_overlap=100,
        child_chunk_size=300,
        child_chunk_overlap=40,
    )
    for fpath in generated_files:
        raw_bytes = fpath.read_bytes()
        with session_factory() as db:
            doc = indexer.ingest_bytes(
                db=db,
                filename=fpath.name,
                file_bytes=raw_bytes,
                chunk_params=chunk_params,
                force_overwrite=True,
                patch_version=patch_version,
            )
            ingested += 1
            logger.info(
                "入库成功 [%d/%d] | %s | parents=%d | children=%d | patch=%s",
                ingested,
                len(generated_files),
                doc.filename,
                doc.parent_count,
                doc.child_count,
                doc.patch_version,
            )

    answer_cache.invalidate_all(f"批量爬取并入库 {ingested} 篇海克斯攻略")
    qdrant_store.close()
    engine.dispose()
    logger.info("全流程完成！共入库 %d 篇攻略文档，总耗时 %.1fs", ingested, time.perf_counter() - t0)


if __name__ == "__main__":
    main()
