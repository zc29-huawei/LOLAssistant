from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import Augment, Champion, GameItem, HeroAugmentStat
from app.dictionary.pinyin_utils import clean_effect_markup, normalize_slug, to_pinyin_pair
from app.dictionary.seed_data import (
    SEED_AUGMENTS,
    SEED_CHAMPIONS,
    SEED_HERO_AUGMENT_STATS,
    SEED_ITEMS,
    SEED_PATCH,
)
from app.rag_graph.prompts import LOL_ALIAS_MAP

logger = logging.getLogger(__name__)

TENCENT_HERO_LIST_URL = "https://game.gtimg.cn/images/lol/act/img/js/heroList/hero_list.js"
TENCENT_ITEMS_URL = "https://game.gtimg.cn/images/lol/act/img/js/items/items.js"
ARAM_MAYHEM_ZH_URL = "https://arammayhem.com/search-index/zh-cn.json"
CDRAGON_CHERRY_AUGMENTS_URL = (
    "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/zh_cn/v1/cherry-augments.json"
)


def _parse_float_pct(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return round(float(raw), 2)
    s = str(raw).strip().rstrip("%").strip()
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _normalize_rarity(raw: str | None) -> str:
    val = (raw or "").strip().lower()
    if "prism" in val or val in {"2", "彩", "棱彩"}:
        return "prismatic"
    if "gold" in val or val in {"1", "金", "黄金"}:
        return "gold"
    return "silver"


def _build_reverse_alias_map() -> dict[str, list[str]]:
    rev: dict[str, list[str]] = {}
    for alias, canonical in LOL_ALIAS_MAP.items():
        if " " in canonical:
            continue
        rev.setdefault(canonical, []).append(alias)
    return rev


def parse_stats_csv(csv_text: str) -> list[dict[str, Any]]:
    """Parse CSV text with header (champion,augment,tier,win_rate,pick_rate,synergy_note)."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    records: list[dict[str, Any]] = []
    for row in reader:
        if not row:
            continue
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        champ = norm.get("champion") or norm.get("champion_id") or norm.get("hero") or ""
        aug = norm.get("augment") or norm.get("augment_id") or ""
        if not champ or not aug:
            continue
        records.append(
            {
                "champion": champ,
                "augment": aug,
                "tier": norm.get("tier") or "A",
                "win_rate": _parse_float_pct(norm.get("win_rate")),
                "pick_rate": _parse_float_pct(norm.get("pick_rate")),
                "synergy_note": norm.get("synergy_note") or norm.get("note") or "",
            }
        )
    return records


class DictionarySyncService:
    """Manages Three-Engine structured dictionary seeding, remote sync, snapshot, and CSV/JSON stats import."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    @property
    def snapshot_path(self) -> Path:
        return self.settings.dictionary_snapshot_dir / "latest_dictionary.json"

    def ensure_seeded(self, db: Session) -> dict[str, int]:
        champ_count = int(db.scalar(select(func.count(Champion.id))) or 0)
        aug_count = int(db.scalar(select(func.count(Augment.id))) or 0)

        # If a richer offline snapshot exists while PG only holds the minimal built-in seed,
        # automatically upgrade PG from the snapshot (preserving custom overrides).
        if self.snapshot_path.is_file():
            try:
                payload = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
                snap_champs = len(payload.get("champions") or [])
                snap_augs = len(payload.get("augments") or [])
                if champ_count == 0 or aug_count == 0 or (
                    (champ_count < 50 and snap_champs >= 100)
                    or (aug_count < 50 and snap_augs >= 100)
                ):
                    counts = self._apply_snapshot_payload(db, payload, overwrite_custom=False)
                    logger.info(
                        "[Dictionary] 已从本地全量快照加载/升级三引擎词典 | champions=%d | items=%d | augments=%d | stats=%d",
                        counts["champions"],
                        counts["items"],
                        counts["augments"],
                        counts["stats"],
                    )
                    return counts
            except Exception:
                logger.exception("[Dictionary] 读取本地快照失败，降级使用内置种子词典")

        if champ_count > 0 and aug_count > 0:
            return {
                "champions": champ_count,
                "items": int(db.scalar(select(func.count(GameItem.id))) or 0),
                "augments": aug_count,
                "stats": int(db.scalar(select(func.count(HeroAugmentStat.id))) or 0),
            }

        counts = self._apply_snapshot_payload(
            db,
            {
                "patch": SEED_PATCH,
                "champions": SEED_CHAMPIONS,
                "items": SEED_ITEMS,
                "augments": SEED_AUGMENTS,
                "stats": SEED_HERO_AUGMENT_STATS,
            },
            overwrite_custom=False,
        )
        logger.info(
            "[Dictionary] 已从内置种子初始化三引擎词典 | champions=%d | items=%d | augments=%d | stats=%d",
            counts["champions"],
            counts["items"],
            counts["augments"],
            counts["stats"],
        )
        return counts

    def sync_from_remote(
        self,
        db: Session,
        overwrite_custom: bool = False,
        transport: httpx.BaseTransport | None = None,
        save_snapshot: bool = True,
    ) -> dict[str, Any]:
        """Fetch latest champions, items, ARAM Mayhem augments & hero-augment combos from verified endpoints."""
        rev_aliases = _build_reverse_alias_map()
        champions_by_id: dict[str, dict[str, Any]] = {}
        items_by_id: dict[str, dict[str, Any]] = {}
        augments_by_id: dict[str, dict[str, Any]] = {}
        stats_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
        sources_report: dict[str, str] = {}
        detected_patch = SEED_PATCH

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }

        with httpx.Client(
            timeout=20.0,
            follow_redirects=True,
            headers=headers,
            transport=transport,
        ) as client:
            # 1. Tencent Official Hero List (note: title=proper name "拉克丝", name=epithet "光辉女郎")
            try:
                resp = client.get(TENCENT_HERO_LIST_URL)
                resp.raise_for_status()
                hero_data = resp.json()
                for h in hero_data.get("hero") or []:
                    cid = str(h.get("alias") or "").strip()
                    if not cid:
                        continue
                    name_zh = str(h.get("title") or h.get("name") or cid).strip()
                    title_zh = str(h.get("name") or "").strip()
                    aliases = list(dict.fromkeys([title_zh, *rev_aliases.get(name_zh, [])]))
                    aliases = [a for a in aliases if a and a != name_zh]
                    champions_by_id[cid] = {
                        "id": cid,
                        "hero_numeric_id": str(h.get("heroId") or ""),
                        "name_zh": name_zh,
                        "title_zh": title_zh,
                        "name_en": cid,
                        "roles": list(h.get("roles") or []),
                        "aliases": aliases,
                        "icon_url": f"https://game.gtimg.cn/images/lol/act/img/champion/{cid}.png",
                    }
                sources_report["tencent_heroes"] = f"ok ({len(champions_by_id)})"
            except Exception as exc:
                logger.warning("[Dictionary] 腾讯英雄列表拉取失败: %s", exc)
                sources_report["tencent_heroes"] = f"failed: {exc}"

            # 2. Tencent Official Items List
            try:
                resp = client.get(TENCENT_ITEMS_URL)
                resp.raise_for_status()
                items_data = resp.json()
                for it in items_data.get("items") or []:
                    iid = str(it.get("itemId") or "").strip()
                    name_zh = str(it.get("name") or "").strip()
                    if not iid or not name_zh:
                        continue
                    raw_desc = (
                        it.get("brawl_mode_desc")
                        or it.get("item_desc")
                        or it.get("plaintext")
                        or it.get("description")
                        or ""
                    )
                    price_raw = it.get("total") or it.get("price") or 0
                    try:
                        price_val = int(price_raw)
                    except (TypeError, ValueError):
                        price_val = 0
                    items_by_id[iid] = {
                        "id": iid,
                        "name_zh": name_zh,
                        "name_en": None,
                        "price": price_val,
                        "plain_desc": clean_effect_markup(str(raw_desc)),
                        "tags": list(it.get("types") or []),
                        "keywords": str(it.get("keywords") or ""),
                        "icon_url": str(it.get("iconPath") or "") or None,
                    }
                sources_report["tencent_items"] = f"ok ({len(items_by_id)})"
            except Exception as exc:
                logger.warning("[Dictionary] 腾讯装备列表拉取失败: %s", exc)
                sources_report["tencent_items"] = f"failed: {exc}"

            # 3. ARAM Mayhem zh-cn Index (champions tier/winRate, 298 augments, synergySets, 415+ combos)
            try:
                resp = client.get(ARAM_MAYHEM_ZH_URL)
                resp.raise_for_status()
                am_data = resp.json()
                if am_data.get("patch"):
                    detected_patch = str(am_data["patch"]).strip()

                # Synergy set lookup: english augment name -> list of zh-CN set names
                set_tags_by_en: dict[str, list[str]] = {}
                for syn in am_data.get("synergySets") or []:
                    syn_name = (syn.get("name") or {}).get("zh-CN") or (syn.get("name") or {}).get("en")
                    if not syn_name:
                        continue
                    for aug_ref in syn.get("augments") or []:
                        key = normalize_slug(str(aug_ref))
                        set_tags_by_en.setdefault(key, [])
                        if syn_name not in set_tags_by_en[key]:
                            set_tags_by_en[key].append(syn_name)

                # Merge champions tier/winRate (title.zh-CN = proper name, name.zh-CN = epithet)
                for c in am_data.get("champions") or []:
                    cid = str(c.get("championId") or c.get("id") or "").strip()
                    if not cid:
                        continue
                    name_obj = c.get("name") or {}
                    title_obj = c.get("title") or {}
                    proper_zh = str(title_obj.get("zh-CN") or name_obj.get("zh-CN") or cid).strip()
                    epithet_zh = str(name_obj.get("zh-CN") or "").strip()
                    en_name = str(name_obj.get("en") or cid).strip()
                    win_rate = _parse_float_pct(c.get("winRate"))
                    tier = str(c.get("tier") or "").strip() or None
                    icon = str(c.get("icon") or "").strip() or None

                    if cid in champions_by_id:
                        champions_by_id[cid]["name_en"] = en_name
                        champions_by_id[cid]["aram_tier"] = tier
                        champions_by_id[cid]["aram_win_rate"] = win_rate
                        champions_by_id[cid]["patch_version"] = detected_patch
                        if icon and not champions_by_id[cid].get("icon_url"):
                            champions_by_id[cid]["icon_url"] = icon
                    else:
                        aliases = list(dict.fromkeys([epithet_zh, *rev_aliases.get(proper_zh, [])]))
                        aliases = [a for a in aliases if a and a != proper_zh]
                        champions_by_id[cid] = {
                            "id": cid,
                            "hero_numeric_id": None,
                            "name_zh": proper_zh,
                            "title_zh": epithet_zh,
                            "name_en": en_name,
                            "roles": [],
                            "aliases": aliases,
                            "aram_tier": tier,
                            "aram_win_rate": win_rate,
                            "icon_url": icon,
                            "patch_version": detected_patch,
                        }

                # Augments
                for a in am_data.get("augments") or []:
                    raw_id = str(a.get("id") or "").strip()
                    if not raw_id:
                        continue
                    aid = normalize_slug(raw_id)
                    name_obj = a.get("name") or {}
                    desc_obj = a.get("description") or {}
                    name_zh = str(name_obj.get("zh-CN") or name_obj.get("en") or aid).strip()
                    name_en = str(name_obj.get("en") or "").strip()
                    rarity = _normalize_rarity(a.get("rarity"))
                    desc_zh = clean_effect_markup(desc_obj.get("zh-CN") or desc_obj.get("en") or "")
                    icon_raw = str(a.get("icon") or "").strip()
                    icon_url = (
                        f"https://arammayhem.com{icon_raw}"
                        if icon_raw.startswith("/")
                        else (icon_raw or None)
                    )
                    tags = list(
                        dict.fromkeys(
                            [
                                *set_tags_by_en.get(aid, []),
                                *set_tags_by_en.get(normalize_slug(name_en), []),
                            ]
                        )
                    )
                    aliases = list(dict.fromkeys(rev_aliases.get(name_zh, [])))
                    augments_by_id[aid] = {
                        "id": aid,
                        "api_name": None,
                        "name_zh": name_zh,
                        "name_en": name_en,
                        "rarity": rarity,
                        "description_zh": desc_zh,
                        "tags": tags,
                        "aliases": aliases,
                        "icon_url": icon_url,
                        "patch_version": detected_patch,
                    }

                # Hero x Augment Combos -> HeroAugmentStat
                for combo in am_data.get("combos") or []:
                    cid = str(combo.get("championId") or "").strip()
                    tier = str(combo.get("tier") or "A").strip()
                    desc_obj = combo.get("desc") or {}
                    note = clean_effect_markup(desc_obj.get("zh-CN") or desc_obj.get("en") or "")
                    if not cid:
                        continue
                    for raw_aid in combo.get("augmentIds") or []:
                        aid = normalize_slug(str(raw_aid))
                        if not aid:
                            continue
                        stats_by_pair[(cid, aid)] = {
                            "champion_id": cid,
                            "augment_id": aid,
                            "tier": tier,
                            "win_rate": None,
                            "pick_rate": None,
                            "synergy_note": note,
                            "source": "sync",
                            "patch_version": detected_patch,
                        }

                sources_report["arammayhem"] = (
                    f"ok (patch={detected_patch}, augments={len(augments_by_id)}, combos={len(stats_by_pair)})"
                )
            except Exception as exc:
                logger.warning("[Dictionary] ARAM Mayhem 中文索引拉取失败: %s", exc)
                sources_report["arammayhem"] = f"failed: {exc}"

            # 4. CommunityDragon Official Client Cross-Reference (api_name & ARAM_* check)
            try:
                resp = client.get(CDRAGON_CHERRY_AUGMENTS_URL)
                resp.raise_for_status()
                cherry_list = resp.json()
                aug_by_zh = {v["name_zh"]: k for k, v in augments_by_id.items()}
                enriched = 0
                for item in cherry_list or []:
                    name_tra = str(item.get("nameTRA") or "").strip()
                    api_name = str(item.get("augmentNameId") or "").strip()
                    if not name_tra or not api_name:
                        continue
                    if name_tra in aug_by_zh:
                        target = augments_by_id[aug_by_zh[name_tra]]
                        if not target.get("api_name") or api_name.startswith("ARAM_"):
                            target["api_name"] = api_name
                            enriched += 1
                sources_report["communitydragon"] = f"ok (enriched_api_names={enriched})"
            except Exception as exc:
                logger.warning("[Dictionary] CommunityDragon 交叉校验失败（已忽略）: %s", exc)
                sources_report["communitydragon"] = f"skipped: {exc}"

        # Always merge curated seed aliases / fallback records without overwriting richer remote data
        for sc in SEED_CHAMPIONS:
            cid = sc["id"]
            if cid not in champions_by_id:
                champions_by_id[cid] = {**sc, "patch_version": detected_patch}
            else:
                merged_aliases = list(
                    dict.fromkeys([*(champions_by_id[cid].get("aliases") or []), *(sc.get("aliases") or [])])
                )
                champions_by_id[cid]["aliases"] = merged_aliases

        for si in SEED_ITEMS:
            if si["id"] not in items_by_id:
                items_by_id[si["id"]] = dict(si)

        aug_id_by_zh = {v["name_zh"]: k for k, v in augments_by_id.items()}
        for sa in SEED_AUGMENTS:
            existing_aid = sa["id"] if sa["id"] in augments_by_id else aug_id_by_zh.get(sa["name_zh"])
            if not existing_aid:
                # Also check if any alias matches an existing augment's name_zh (e.g. 碰不到的 <-> 你摸不到)
                for al in sa.get("aliases") or []:
                    if al in aug_id_by_zh:
                        existing_aid = aug_id_by_zh[al]
                        break
            if existing_aid:
                target = augments_by_id[existing_aid]
                extra_aliases = [sa["name_zh"], *(sa.get("aliases") or [])]
                merged_aliases = [
                    a
                    for a in dict.fromkeys([*(target.get("aliases") or []), *extra_aliases])
                    if a and a != target["name_zh"]
                ]
                target["aliases"] = merged_aliases
                if not target.get("description_zh") and sa.get("description_zh"):
                    target["description_zh"] = sa["description_zh"]
            else:
                augments_by_id[sa["id"]] = {**sa, "patch_version": detected_patch}
                aug_id_by_zh[sa["name_zh"]] = sa["id"]

        # Map seed stats using resolved augment IDs
        alias_to_aid: dict[str, str] = {}
        for aid, a in augments_by_id.items():
            alias_to_aid[aid] = aid
            alias_to_aid[a["name_zh"]] = aid
            for al in a.get("aliases") or []:
                alias_to_aid[al] = aid

        for ss in SEED_HERO_AUGMENT_STATS:
            resolved_aid = alias_to_aid.get(ss["augment_id"])
            if not resolved_aid:
                seed_aug = next((x for x in SEED_AUGMENTS if x["id"] == ss["augment_id"]), None)
                if seed_aug:
                    resolved_aid = alias_to_aid.get(seed_aug["name_zh"])
            if not resolved_aid:
                continue
            pair = (ss["champion_id"], resolved_aid)
            if pair not in stats_by_pair:
                stats_by_pair[pair] = {
                    **ss,
                    "augment_id": resolved_aid,
                    "source": "seed",
                    "patch_version": detected_patch,
                }
            elif stats_by_pair[pair].get("win_rate") is None and ss.get("win_rate") is not None:
                stats_by_pair[pair]["win_rate"] = ss["win_rate"]
                stats_by_pair[pair]["pick_rate"] = ss.get("pick_rate")

        payload = {
            "patch": detected_patch,
            "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "champions": list(champions_by_id.values()),
            "items": list(items_by_id.values()),
            "augments": list(augments_by_id.values()),
            "stats": list(stats_by_pair.values()),
        }

        counts = self._apply_snapshot_payload(db, payload, overwrite_custom=overwrite_custom)

        if save_snapshot:
            self.settings.ensure_data_dirs()
            self.snapshot_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        logger.info(
            "[Dictionary] 在线同步完成 | patch=%s | champions=%d | items=%d | augments=%d | stats=%d | sources=%s",
            detected_patch,
            counts["champions"],
            counts["items"],
            counts["augments"],
            counts["stats"],
            sources_report,
        )
        return {
            "patch_version": detected_patch,
            "counts": counts,
            "sources": sources_report,
            "snapshot_path": str(self.snapshot_path) if save_snapshot else None,
        }

    def _apply_snapshot_payload(
        self,
        db: Session,
        payload: dict[str, Any],
        overwrite_custom: bool = False,
    ) -> dict[str, int]:
        patch = str(payload.get("patch") or SEED_PATCH)

        # Upsert Champions
        existing_champs = {c.id: c for c in db.scalars(select(Champion)).all()}
        for c in payload.get("champions") or []:
            cid = str(c["id"])
            name_zh = str(c.get("name_zh") or cid)
            title_zh = str(c.get("title_zh") or "")
            p_full_1, p_init_1 = to_pinyin_pair(name_zh)
            p_full_2, p_init_2 = to_pinyin_pair(title_zh)
            pinyin_full = " ".join(x for x in (p_full_1, p_full_2) if x)
            pinyin_initials = " ".join(x for x in (p_init_1, p_init_2) if x)
            row = existing_champs.get(cid)
            if row is None:
                row = Champion(id=cid, name_zh=name_zh)
                db.add(row)
                existing_champs[cid] = row
            row.hero_numeric_id = c.get("hero_numeric_id")
            row.name_zh = name_zh
            row.title_zh = title_zh
            row.name_en = str(c.get("name_en") or cid)
            row.roles = list(c.get("roles") or [])
            row.aliases = list(c.get("aliases") or [])
            row.pinyin_full = pinyin_full
            row.pinyin_initials = pinyin_initials
            row.aram_tier = c.get("aram_tier")
            row.aram_win_rate = c.get("aram_win_rate")
            row.icon_url = c.get("icon_url")
            row.patch_version = c.get("patch_version") or patch

        # Upsert Items
        existing_items = {it.id: it for it in db.scalars(select(GameItem)).all()}
        for it in payload.get("items") or []:
            iid = str(it["id"])
            name_zh = str(it.get("name_zh") or iid)
            _, p_init = to_pinyin_pair(name_zh)
            row = existing_items.get(iid)
            if row is None:
                row = GameItem(id=iid, name_zh=name_zh)
                db.add(row)
                existing_items[iid] = row
            row.name_zh = name_zh
            row.name_en = it.get("name_en")
            row.price = int(it.get("price") or 0)
            row.plain_desc = str(it.get("plain_desc") or "")
            row.tags = list(it.get("tags") or [])
            row.keywords = str(it.get("keywords") or "")
            row.pinyin_initials = p_init
            row.icon_url = it.get("icon_url")

        # Upsert Augments (respect is_custom_override)
        existing_augs = {a.id: a for a in db.scalars(select(Augment)).all()}
        for a in payload.get("augments") or []:
            aid = normalize_slug(str(a["id"]))
            if not aid:
                continue
            name_zh = str(a.get("name_zh") or aid)
            p_full, p_init = to_pinyin_pair(name_zh)
            row = existing_augs.get(aid)
            if row is None:
                row = Augment(id=aid, name_zh=name_zh)
                db.add(row)
                existing_augs[aid] = row
            elif row.is_custom_override and not overwrite_custom:
                # Preserve user's manual numerical override & rarity; only refresh empty metadata
                if not row.api_name and a.get("api_name"):
                    row.api_name = a.get("api_name")
                if not row.icon_url and a.get("icon_url"):
                    row.icon_url = a.get("icon_url")
                continue

            row.api_name = a.get("api_name") or row.api_name
            row.name_zh = name_zh
            row.name_en = str(a.get("name_en") or "")
            row.rarity = _normalize_rarity(a.get("rarity"))
            row.description_zh = str(a.get("description_zh") or "")
            row.tags = list(a.get("tags") or [])
            row.aliases = list(a.get("aliases") or [])
            row.pinyin_full = p_full
            row.pinyin_initials = p_init
            row.icon_url = a.get("icon_url")
            row.patch_version = a.get("patch_version") or patch
            if overwrite_custom:
                row.is_custom_override = False

        # Upsert HeroAugmentStats (do not clobber manual/import overrides unless empty)
        existing_stats = {
            (s.champion_id, s.augment_id): s
            for s in db.scalars(select(HeroAugmentStat)).all()
        }
        for s in payload.get("stats") or []:
            cid = str(s.get("champion_id") or "").strip()
            aid = normalize_slug(str(s.get("augment_id") or ""))
            if not cid or not aid:
                continue
            pair = (cid, aid)
            row = existing_stats.get(pair)
            if row is not None and row.source in {"import", "manual"} and not overwrite_custom:
                continue
            if row is None:
                row = HeroAugmentStat(champion_id=cid, augment_id=aid)
                db.add(row)
                existing_stats[pair] = row
            row.tier = str(s.get("tier") or "A").strip()
            row.win_rate = _parse_float_pct(s.get("win_rate"))
            row.pick_rate = _parse_float_pct(s.get("pick_rate"))
            row.synergy_note = str(s.get("synergy_note") or "")
            row.source = str(s.get("source") or "sync")
            row.patch_version = s.get("patch_version") or patch

        db.commit()
        return {
            "champions": len(existing_champs),
            "items": len(existing_items),
            "augments": len(existing_augs),
            "stats": len(existing_stats),
        }

    def import_stats(
        self,
        db: Session,
        records: list[dict[str, Any]],
        patch_version: str | None = None,
    ) -> dict[str, int]:
        """Batch import HeroAugmentStat rows resolving Chinese/English hero & augment names."""
        champ_lookup: dict[str, str] = {"*": "*", "通用": "*", "all": "*"}
        for c in db.scalars(select(Champion)).all():
            champ_lookup[c.id.lower()] = c.id
            champ_lookup[c.name_zh.lower()] = c.id
            if c.title_zh:
                champ_lookup[c.title_zh.lower()] = c.id
            for al in c.aliases or []:
                champ_lookup[str(al).lower()] = c.id

        aug_lookup: dict[str, str] = {}
        for a in db.scalars(select(Augment)).all():
            aug_lookup[a.id.lower()] = a.id
            aug_lookup[a.name_zh.lower()] = a.id
            if a.name_en:
                aug_lookup[a.name_en.lower()] = a.id
                aug_lookup[normalize_slug(a.name_en)] = a.id
            for al in a.aliases or []:
                aug_lookup[str(al).lower()] = a.id

        existing_stats = {
            (s.champion_id, s.augment_id): s
            for s in db.scalars(select(HeroAugmentStat)).all()
        }

        imported = 0
        skipped = 0
        for rec in records:
            raw_champ = str(rec.get("champion") or rec.get("champion_id") or "").strip()
            raw_aug = str(rec.get("augment") or rec.get("augment_id") or "").strip()
            if not raw_champ or not raw_aug:
                skipped += 1
                continue
            cid = champ_lookup.get(raw_champ.lower()) or raw_champ
            aid = aug_lookup.get(raw_aug.lower()) or aug_lookup.get(normalize_slug(raw_aug))
            if not aid:
                skipped += 1
                continue

            pair = (cid, aid)
            row = existing_stats.get(pair)
            if row is None:
                row = HeroAugmentStat(champion_id=cid, augment_id=aid)
                db.add(row)
                existing_stats[pair] = row
            row.tier = str(rec.get("tier") or "A").strip()
            row.win_rate = _parse_float_pct(rec.get("win_rate"))
            row.pick_rate = _parse_float_pct(rec.get("pick_rate"))
            row.synergy_note = str(rec.get("synergy_note") or rec.get("note") or "").strip()
            row.source = "import"
            if patch_version:
                row.patch_version = patch_version.strip()
            imported += 1

        db.commit()
        return {"imported": imported, "skipped": skipped, "total_stats": len(existing_stats)}
