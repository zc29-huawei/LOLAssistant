from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import AppServices
from app.db.models import Augment, Champion, GameItem, HeroAugmentStat
from app.dictionary.pinyin_utils import normalize_slug, to_pinyin_pair
from app.dictionary.sync_service import parse_stats_csv

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/dictionary", tags=["Three-Engine Dictionary & Stats"])


class SyncDictionaryRequest(BaseModel):
    overwrite_custom: bool = False


class AugmentUpsertRequest(BaseModel):
    id: str | None = None
    name_zh: str
    name_en: str = ""
    rarity: Literal["silver", "gold", "prismatic"] = "silver"
    description_zh: str = ""
    tags: list[str] = []
    aliases: list[str] = []
    patch_version: str | None = None


class ImportStatsRequest(BaseModel):
    format: Literal["csv", "json"] = "csv"
    csv_text: str | None = None
    records: list[dict[str, Any]] | None = None
    patch_version: str | None = None


def _serialize_augment(a: Augment) -> dict[str, Any]:
    return {
        "id": a.id,
        "api_name": a.api_name,
        "name_zh": a.name_zh,
        "name_en": a.name_en,
        "rarity": a.rarity,
        "description_zh": a.description_zh,
        "tags": a.tags or [],
        "aliases": a.aliases or [],
        "pinyin_full": a.pinyin_full,
        "pinyin_initials": a.pinyin_initials,
        "icon_url": a.icon_url,
        "patch_version": a.patch_version,
        "is_custom_override": a.is_custom_override,
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
    }


def _serialize_champion(c: Champion) -> dict[str, Any]:
    return {
        "id": c.id,
        "hero_numeric_id": c.hero_numeric_id,
        "name_zh": c.name_zh,
        "title_zh": c.title_zh,
        "name_en": c.name_en,
        "roles": c.roles or [],
        "aliases": c.aliases or [],
        "pinyin_full": c.pinyin_full,
        "pinyin_initials": c.pinyin_initials,
        "aram_tier": c.aram_tier,
        "aram_win_rate": c.aram_win_rate,
        "icon_url": c.icon_url,
        "patch_version": c.patch_version,
    }


@router.get("/summary")
def get_dictionary_summary(request: Request):
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        champions = int(db.scalar(select(func.count(Champion.id))) or 0)
        items = int(db.scalar(select(func.count(GameItem.id))) or 0)
        augments_total = int(db.scalar(select(func.count(Augment.id))) or 0)
        stats_total = int(db.scalar(select(func.count(HeroAugmentStat.id))) or 0)
        rarity_rows = db.execute(
            select(Augment.rarity, func.count(Augment.id)).group_by(Augment.rarity)
        ).all()
        by_rarity = {"silver": 0, "gold": 0, "prismatic": 0}
        for r, cnt in rarity_rows:
            if r in by_rarity:
                by_rarity[r] = int(cnt)
        latest_patch = db.scalar(
            select(Augment.patch_version)
            .where(Augment.patch_version.is_not(None))
            .order_by(Augment.updated_at.desc())
            .limit(1)
        )
        custom_overrides = int(
            db.scalar(select(func.count(Augment.id)).where(Augment.is_custom_override.is_(True))) or 0
        )
        return {
            "champions": champions,
            "items": items,
            "augments": augments_total,
            "augments_by_rarity": by_rarity,
            "custom_overrides": custom_overrides,
            "stats": stats_total,
            "patch_version": latest_patch,
            "snapshot_exists": services.dictionary_sync.snapshot_path.is_file(),
        }


@router.post("/sync")
def sync_dictionary(payload: SyncDictionaryRequest, request: Request):
    services: AppServices = request.app.state.services
    logger.info("[Dictionary API] 开始在线同步三引擎词典 | overwrite_custom=%s", payload.overwrite_custom)
    with services.session_factory() as db:
        try:
            result = services.dictionary_sync.sync_from_remote(
                db=db,
                overwrite_custom=payload.overwrite_custom,
            )
            services.entity_tagger.bump_version()
            services.answer_cache.invalidate_all("字典在线同步")
            return result
        except Exception as exc:
            logger.exception("[Dictionary API] 在线同步失败")
            raise HTTPException(status_code=502, detail=f"同步三引擎词典失败: {exc}") from exc


@router.get("/augments")
def list_augments(
    request: Request,
    q: str = Query("", description="中文名 / 英文名 / 拼音全拼 / 拼音首字母 (如 zghs)"),
    rarity: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    services: AppServices = request.app.state.services
    q_clean = q.strip().lower()
    with services.session_factory() as db:
        stmt = select(Augment).order_by(Augment.rarity.desc(), Augment.name_zh.asc())
        if rarity in {"silver", "gold", "prismatic"}:
            stmt = stmt.where(Augment.rarity == rarity)
        rows = db.scalars(stmt).all()

        if q_clean:
            scored: list[tuple[int, Augment]] = []
            for a in rows:
                aliases_str = " ".join(str(x).lower() for x in (a.aliases or []))
                if a.name_zh.lower() == q_clean or a.pinyin_initials == q_clean:
                    scored.append((0, a))
                elif (
                    a.pinyin_initials.startswith(q_clean)
                    or a.name_zh.lower().startswith(q_clean)
                    or a.pinyin_full.startswith(q_clean)
                ):
                    scored.append((1, a))
                elif (
                    q_clean in a.name_zh.lower()
                    or q_clean in a.name_en.lower()
                    or q_clean in a.pinyin_initials
                    or q_clean in a.pinyin_full
                    or q_clean in aliases_str
                    or q_clean in a.description_zh.lower()
                ):
                    scored.append((2, a))
            scored.sort(key=lambda pair: (pair[0], pair[1].name_zh))
            matched = [a for _, a in scored[:limit]]
        else:
            matched = list(rows[:limit])

        return {"total": len(matched), "augments": [_serialize_augment(a) for a in matched]}


def _upsert_custom_augment(
    services: AppServices,
    augment_id: str | None,
    payload: AugmentUpsertRequest,
) -> dict[str, Any]:
    name_zh = payload.name_zh.strip()
    if not name_zh:
        raise HTTPException(status_code=400, detail="海克斯中文名称不能为空。")

    p_full, p_init = to_pinyin_pair(name_zh)
    resolved_id = normalize_slug(augment_id or payload.id or payload.name_en or p_full)
    if not resolved_id:
        raise HTTPException(status_code=400, detail="无法生成合法的海克斯 ID。")

    with services.session_factory() as db:
        row = db.get(Augment, resolved_id)
        if row is None:
            row = Augment(id=resolved_id, name_zh=name_zh)
            db.add(row)
        row.name_zh = name_zh
        row.name_en = payload.name_en.strip()
        row.rarity = payload.rarity
        row.description_zh = payload.description_zh.strip()
        row.tags = [t.strip() for t in payload.tags if t and t.strip()]
        row.aliases = [a.strip() for a in payload.aliases if a and a.strip() and a.strip() != name_zh]
        row.pinyin_full = p_full
        row.pinyin_initials = p_init
        if payload.patch_version:
            row.patch_version = payload.patch_version.strip()
        row.is_custom_override = True
        db.commit()
        db.refresh(row)
        services.entity_tagger.bump_version()
        services.answer_cache.invalidate_all(f"覆写海克斯 {row.id}")
        logger.info("[Dictionary API] 手动保存/覆写海克斯 | id=%s | name=%s", row.id, row.name_zh)
        return _serialize_augment(row)


@router.post("/augments")
def create_or_update_augment(payload: AugmentUpsertRequest, request: Request):
    services: AppServices = request.app.state.services
    return _upsert_custom_augment(services, payload.id, payload)


@router.put("/augments/{augment_id}")
def update_augment(augment_id: str, payload: AugmentUpsertRequest, request: Request):
    services: AppServices = request.app.state.services
    return _upsert_custom_augment(services, augment_id, payload)


@router.get("/champions")
def list_champions(
    request: Request,
    q: str = Query("", description="英雄中文名 / 称号 / 英文ID / 拼音首字母"),
    limit: int = Query(100, ge=1, le=300),
):
    services: AppServices = request.app.state.services
    q_clean = q.strip().lower()
    with services.session_factory() as db:
        rows = db.scalars(select(Champion).order_by(Champion.name_zh.asc())).all()
        if q_clean:
            matched: list[Champion] = []
            for c in rows:
                aliases_str = " ".join(str(x).lower() for x in (c.aliases or []))
                if (
                    q_clean in c.id.lower()
                    or q_clean in c.name_zh.lower()
                    or q_clean in c.title_zh.lower()
                    or q_clean in c.pinyin_initials
                    or q_clean in c.pinyin_full
                    or q_clean in aliases_str
                ):
                    matched.append(c)
            matched = matched[:limit]
        else:
            matched = list(rows[:limit])
        return {"total": len(matched), "champions": [_serialize_champion(c) for c in matched]}


@router.get("/stats")
def list_hero_augment_stats(
    request: Request,
    champion: str = Query("", description="英雄ID或中文名"),
    augment: str = Query("", description="海克斯ID或中文名"),
    tier: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    services: AppServices = request.app.state.services
    champ_q = champion.strip().lower()
    aug_q = augment.strip().lower()
    with services.session_factory() as db:
        champ_map = {c.id: c for c in db.scalars(select(Champion)).all()}
        aug_map = {a.id: a for a in db.scalars(select(Augment)).all()}
        stmt = select(HeroAugmentStat).order_by(HeroAugmentStat.updated_at.desc())
        if tier:
            stmt = stmt.where(HeroAugmentStat.tier == tier.strip())
        rows = db.scalars(stmt).all()

        results: list[dict[str, Any]] = []
        for s in rows:
            c = champ_map.get(s.champion_id)
            a = aug_map.get(s.augment_id)
            c_name = c.name_zh if c else ("全英雄通用" if s.champion_id == "*" else s.champion_id)
            a_name = a.name_zh if a else s.augment_id

            if champ_q:
                c_haystack = f"{s.champion_id} {c_name} {c.title_zh if c else ''} {c.pinyin_initials if c else ''}".lower()
                if champ_q not in c_haystack:
                    continue
            if aug_q:
                a_haystack = f"{s.augment_id} {a_name} {a.pinyin_initials if a else ''}".lower()
                if aug_q not in a_haystack:
                    continue

            results.append(
                {
                    "id": s.id,
                    "champion_id": s.champion_id,
                    "champion_name": c_name,
                    "augment_id": s.augment_id,
                    "augment_name": a_name,
                    "augment_rarity": a.rarity if a else None,
                    "tier": s.tier,
                    "win_rate": s.win_rate,
                    "pick_rate": s.pick_rate,
                    "synergy_note": s.synergy_note,
                    "source": s.source,
                    "patch_version": s.patch_version,
                }
            )
            if len(results) >= limit:
                break

        return {"total": len(results), "stats": results}


@router.post("/stats/import")
def import_hero_augment_stats(payload: ImportStatsRequest, request: Request):
    services: AppServices = request.app.state.services
    if payload.format == "csv":
        if not payload.csv_text or not payload.csv_text.strip():
            raise HTTPException(status_code=400, detail="CSV 内容不能为空。")
        records = parse_stats_csv(payload.csv_text)
    else:
        records = payload.records or []
    if not records:
        raise HTTPException(status_code=400, detail="未解析出有效的胜率/梯度记录，请检查列名或格式。")

    with services.session_factory() as db:
        summary = services.dictionary_sync.import_stats(
            db=db,
            records=records,
            patch_version=payload.patch_version,
        )
        logger.info("[Dictionary API] 批量导入英雄×海克斯梯度完成 | %s", summary)
        services.answer_cache.invalidate_all("导入胜率梯度")
        return summary
