from __future__ import annotations

import logging
import socket
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Champion

logger = logging.getLogger(__name__)

LIVE_CLIENT_URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"

# Known item IDs & Chinese/English keywords for tactical enemy profiling
_TANK_HEARTSTEEL_ITEM_IDS = {3084, 3083, 3068, 6665, 3075, 3110}  # Heartsteel, Warmog, Sunfire, Jak'Sho, Thornmail, FH
_TANK_ITEM_KEYWORDS = ("心之钢", "heartsteel", "狂徒", "warmog", "日炎", "千变者贾修", "反甲", "荆棘之甲")

_HEAL_ITEM_IDS = {3072, 3153, 3146, 6617, 3065, 3074, 4633, 6692}  # BT, BotRK, Gunblade, Moonstone, Spirit Visage, Ravenous, Riftmaker, Eclipse
_HEAL_ITEM_KEYWORDS = ("饮血", "破败", "月石", "振奋", "贪欲", "裂隙制造者", "吸血", "救赎", "圣杯")

_HEALER_HERO_IDS = {
    s.lower()
    for s in {
        "Soraka", "Sona", "Milio", "Yuumi", "Nami", "Seraphine", "Taric", "Senna",
        "Aatrox", "Swain", "Vladimir", "DrMundo", "Sylas", "Briar", "Warwick", "Zac", "Illaoi",
    }
}
_POKE_HERO_IDS = {
    s.lower()
    for s in {
        "Lux", "Xerath", "Ziggs", "Jayce", "Ezreal", "Varus", "Velkoz", "Nidalee",
        "Zoe", "Hwei", "Caitlyn", "KogMaw", "Corki", "Jhin", "Karma", "Morgana",
    }
}
_HARD_CC_HERO_IDS = {
    s.lower()
    for s in {
        "Leona", "Nautilus", "Alistar", "Blitzcrank", "Amumu", "Maokai", "Morgana",
        "Lissandra", "Sejuani", "Thresh", "Braum", "Rell", "Malphite", "Galio",
        "Rammus", "ChoGath", "Ornn", "Sion", "Skarner", "Shen", "TahmKench", "Zac",
    }
}


def _normalize_raw_champ_id(raw_name: str) -> str:
    # Riot Live Client rawChampionName looks like "game_character_displayname_Lux"
    text = (raw_name or "").strip()
    if "_" in text:
        text = text.rsplit("_", 1)[-1]
    return text.lower()


def _resolve_champion(
    champ_rows: list[Champion],
    champion_name: str,
    raw_champion_name: str,
) -> Champion | None:
    raw_slug = _normalize_raw_champ_id(raw_champion_name)
    name_clean = (champion_name or "").strip().lower()
    for c in champ_rows:
        if raw_slug and c.id.lower() == raw_slug:
            return c
    for c in champ_rows:
        if name_clean and (
            c.name_zh.lower() == name_clean
            or c.title_zh.lower() == name_clean
            or c.id.lower() == name_clean
            or c.name_en.lower() == name_clean
        ):
            return c
    return None


def _classify_enemy_profile(enemies: list[dict[str, Any]]) -> list[str]:
    """Derive concise tactical tags from enemy champions' roles & purchased items."""
    tags: list[str] = []
    if not enemies:
        return tags

    tank_count = 0
    has_heartsteel_or_heavy_tank_item = False
    healer_count = 0
    heal_item_count = 0
    assassin_count = 0
    poke_count = 0
    cc_count = 0

    for e in enemies:
        cid = str(e.get("champion_id") or "").lower()
        roles = {str(r).lower() for r in (e.get("roles") or [])}
        items = e.get("items") or []

        if "tank" in roles:
            tank_count += 1
        if "assassin" in roles:
            assassin_count += 1
        if cid in _HEALER_HERO_IDS:
            healer_count += 1
        if cid in _POKE_HERO_IDS:
            poke_count += 1
        if cid in _HARD_CC_HERO_IDS or "tank" in roles:
            cc_count += 1

        for it in items:
            item_id = int(it.get("item_id") or 0)
            item_name = str(it.get("name") or "").lower()
            if item_id in _TANK_HEARTSTEEL_ITEM_IDS or any(k in item_name for k in _TANK_ITEM_KEYWORDS):
                has_heartsteel_or_heavy_tank_item = True
            if item_id in _HEAL_ITEM_IDS or any(k in item_name for k in _HEAL_ITEM_KEYWORDS):
                heal_item_count += 1

    if tank_count >= 2 or (tank_count >= 1 and has_heartsteel_or_heavy_tank_item):
        tags.append("敌方多坦克/心之钢")
    if healer_count >= 2 or heal_item_count >= 2 or (healer_count >= 1 and heal_item_count >= 1):
        tags.append("敌方多回复/吸血")
    if assassin_count >= 2:
        tags.append("敌方高爆发刺客")
    if poke_count >= 2:
        tags.append("敌方长手Poke")
    if cc_count >= 2:
        tags.append("敌方多硬控")

    return tags


def get_lan_ipv4_addresses() -> list[str]:
    """Return local LAN IPv4 addresses without sending external network traffic."""
    ips: list[str] = []
    # 1. Primary outbound interface IP via UDP connect (does not emit packets)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            primary = sock.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
        finally:
            sock.close()
    except OSError:
        pass

    # 2. Fallback: inspect local hostname addresses
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = str(info[4][0])
            if addr and not addr.startswith("127.") and not addr.startswith("169.254.") and addr not in ips:
                ips.append(addr)
    except OSError:
        pass

    return ips


class LiveClientService:
    """Strictly read-only Riot Live Client Data (127.0.0.1:2999) reader.

    Compliance guarantee:
    - Only performs HTTP GET to Riot's official local Live Client Data API.
    - Never reads process memory, injects DLLs, hooks DirectX, or sends write commands.
    """

    def __init__(
        self,
        endpoint: str = LIVE_CLIENT_URL,
        timeout_sec: float = 1.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.timeout_sec = timeout_sec
        self._transport = transport

    def fetch_live_game(self, db: Session) -> dict[str, Any]:
        try:
            # Riot Live Client uses a local self-signed TLS cert on 127.0.0.1:2999
            with httpx.Client(
                verify=False,
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = client.get(self.endpoint)
                if resp.status_code != 200:
                    return {
                        "in_game": False,
                        "message": f"局内接口暂不可用 (HTTP {resp.status_code})，请确认已进入对局泉水。",
                    }
                data = resp.json()
        except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError, ValueError):
            return {
                "in_game": False,
                "message": "未检测到进行中的对局（仅在进入泉水/载入完成后 2999 端口才开启）。",
            }

        active_player = data.get("activePlayer") or {}
        all_players = data.get("allPlayers") or []
        game_data = data.get("gameData") or {}

        active_riot_id = str(
            active_player.get("riotId")
            or active_player.get("summonerName")
            or ""
        ).strip().lower()
        active_riot_game_name = str(active_player.get("riotIdGameName") or "").strip().lower()

        champ_rows = list(db.scalars(select(Champion)).all())

        my_player: dict[str, Any] | None = None
        for p in all_players:
            p_rid = str(p.get("riotId") or p.get("summonerName") or "").strip().lower()
            p_gname = str(p.get("riotIdGameName") or "").strip().lower()
            if (active_riot_id and p_rid == active_riot_id) or (
                active_riot_game_name and p_gname == active_riot_game_name
            ):
                my_player = p
                break
        if my_player is None and all_players:
            my_player = all_players[0]

        my_team = str((my_player or {}).get("team") or "ORDER")

        def _serialize_player(p: dict[str, Any]) -> dict[str, Any]:
            champ = _resolve_champion(
                champ_rows,
                str(p.get("championName") or ""),
                str(p.get("rawChampionName") or ""),
            )
            scores = p.get("scores") or {}
            items = [
                {
                    "item_id": int(it.get("itemID") or 0),
                    "name": str(it.get("displayName") or ""),
                    "count": int(it.get("count") or 1),
                }
                for it in (p.get("items") or [])
                if it.get("displayName")
            ]
            return {
                "champion_id": champ.id if champ else _normalize_raw_champ_id(str(p.get("rawChampionName") or "")),
                "champion_name": champ.name_zh if champ else str(p.get("championName") or "未知英雄"),
                "title_zh": champ.title_zh if champ else "",
                "roles": list(champ.roles or []) if champ else [],
                "aram_tier": champ.aram_tier if champ else None,
                "aram_win_rate": champ.aram_win_rate if champ else None,
                "level": int(p.get("level") or 1),
                "kills": int(scores.get("kills") or 0),
                "deaths": int(scores.get("deaths") or 0),
                "assists": int(scores.get("assists") or 0),
                "items": items,
                "is_me": p is my_player,
            }

        allies: list[dict[str, Any]] = []
        enemies: list[dict[str, Any]] = []
        me_serialized: dict[str, Any] | None = None

        for p in all_players:
            sp = _serialize_player(p)
            if sp["is_me"]:
                me_serialized = sp
            if str(p.get("team") or "") == my_team:
                allies.append(sp)
            else:
                enemies.append(sp)

        enemy_tags = _classify_enemy_profile(enemies)
        enemy_names = [e["champion_name"] for e in enemies]
        enemy_profile = "、".join(enemy_tags) if enemy_tags else (
            f"敌方阵容：{'/'.join(enemy_names)}" if enemy_names else ""
        )

        return {
            "in_game": True,
            "game_mode": str(game_data.get("gameMode") or "ARAM"),
            "game_time_sec": int(float(game_data.get("gameTime") or 0)),
            "active_hero": me_serialized,
            "allies": allies,
            "enemies": enemies,
            "enemy_tags": enemy_tags,
            "enemy_profile": enemy_profile,
        }
