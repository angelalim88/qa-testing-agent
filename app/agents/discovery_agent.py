from __future__ import annotations

from app.models.schemas import SiteMap
from app.services.playwright_service import PlaywrightService


class DiscoveryAgent:
    def __init__(self, playwright_service: PlaywrightService) -> None:
        self.playwright_service = playwright_service

    async def run(self, website_url: str) -> tuple[SiteMap, list[str]]:
        return await self.playwright_service.discover_site(website_url)
