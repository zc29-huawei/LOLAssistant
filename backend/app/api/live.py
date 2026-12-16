from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from app.api.deps import AppServices
from app.live_client.service import get_lan_ipv4_addresses

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/live", tags=["Live Client & Second Screen"])


@router.get("/status")
def get_live_game_status(request: Request):
    """Read-only fetch from Riot's local 127.0.0.1:2999 Live Client Data API."""
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        snapshot = services.live_client.fetch_live_game(db)
    if snapshot.get("in_game"):
        hero_name = (snapshot.get("active_hero") or {}).get("champion_name")
        logger.info(
            "[Live] 同步局内阵容成功 | mode=%s | hero=%s | enemies=%d | tags=%s",
            snapshot.get("game_mode"),
            hero_name,
            len(snapshot.get("enemies") or []),
            snapshot.get("enemy_tags"),
        )
    return snapshot


@router.get("/lan-info")
def get_lan_access_info(request: Request):
    """Return local LAN URLs so a phone or tablet on the same Wi-Fi can act as a tactical second screen."""
    port = request.url.port or 8000
    ips = get_lan_ipv4_addresses()
    urls = [f"http://{ip}:{port}" for ip in ips]
    return {
        "port": port,
        "lan_ips": ips,
        "urls": urls,
        "bind_hint": f"uvicorn app.main:app --host 0.0.0.0 --port {port}",
    }
