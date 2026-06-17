from __future__ import annotations

import re
from collections import deque
from typing import Iterable
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import BrowserContext, Error, Page, async_playwright

from app.config import settings
from app.models.schemas import DiscoveredPage, SiteMap, TestCase, TestResult


FORBIDDEN_PATHS = ("/checkout", "/payment", "/pay", "/order-confirmation")
FORBIDDEN_BUTTON_PATTERNS = ("checkout", "pay now", "confirm payment", "place order")


class PlaywrightService:
    async def discover_site(self, website_url: str) -> tuple[SiteMap, list[str]]:
        parsed_root = urlparse(website_url)
        root_domain = parsed_root.netloc
        queue = deque([website_url])
        visited: set[str] = set()
        skipped_actions: list[str] = []
        pages = []
        navigation_labels: set[str] = set()
        product_pages: list[str] = []
        forms_detected: set[str] = set()

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1440, "height": 960})
            try:
                while queue and len(visited) < settings.max_discovery_pages:
                    current_url = queue.popleft()
                    normalized = self._normalize_url(current_url)
                    if normalized in visited or self._is_forbidden_url(current_url):
                        if self._is_forbidden_url(current_url):
                            skipped_actions.append(f"Skipped forbidden path during discovery: {current_url}")
                        continue
                    visited.add(normalized)

                    page = await context.new_page()
                    try:
                        await page.goto(current_url, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(800)
                        page_info, page_navigation = await self._extract_page_info(page)
                        pages.append(page_info)
                        navigation_labels.update(page_navigation)
                        forms_detected.update(page_info.forms)
                        if page_info.page_type == "product":
                            product_pages.append(page_info.url)

                        for link in page_info.links:
                            if len(visited) + len(queue) >= settings.max_discovery_pages * 2:
                                break
                            next_url = urljoin(current_url, link)
                            if self._should_visit(next_url, root_domain):
                                queue.append(next_url)
                            elif self._is_forbidden_url(next_url):
                                skipped_actions.append(f"Skipped forbidden link during discovery: {next_url}")
                    finally:
                        await page.close()
            finally:
                await context.close()
                await browser.close()

        site_map = SiteMap(
            root_url=website_url,
            domain=root_domain,
            pages=pages,
            navigation_labels=sorted(navigation_labels),
            product_pages=product_pages,
            forms_detected=sorted(forms_detected),
            skipped_targets=skipped_actions,
            discovery_notes=[
                f"Scanned up to {settings.max_discovery_pages} same-domain pages.",
                "Dangerous routes and actions were excluded by safety policy.",
            ],
        )
        return site_map, skipped_actions

    async def execute_test_cases(
        self,
        website_url: str,
        site_map: SiteMap,
        test_cases: list[TestCase],
        run_slug: str,
    ) -> tuple[list[TestResult], list[str]]:
        skipped_actions: list[str] = []
        results: list[TestResult] = []

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1440, "height": 960})
            page = await context.new_page()
            try:
                for test_case in test_cases:
                    try:
                        result, new_skips = await self._run_test_case(page, context, website_url, site_map, test_case, run_slug)
                        skipped_actions.extend(new_skips)
                        results.append(result)
                    except Exception as exc:  # pragma: no cover - broad to keep test run alive
                        screenshot_path = await self._capture_failure(page, run_slug, test_case.test_case_id)
                        results.append(
                            TestResult(
                                test_case_id=test_case.test_case_id,
                                status="FAIL",
                                executed_url=page.url or website_url,
                                details=f"Unhandled exception during test execution for {test_case.title}.",
                                error_message=str(exc),
                                screenshot_path=screenshot_path,
                            )
                        )
            finally:
                await page.close()
                await context.close()
                await browser.close()

        return results, skipped_actions

    async def _run_test_case(
        self,
        page: Page,
        context: BrowserContext,
        website_url: str,
        site_map: SiteMap,
        test_case: TestCase,
        run_slug: str,
    ) -> tuple[TestResult, list[str]]:
        skips: list[str] = []
        await page.goto(website_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(800)

        match test_case.key:
            case "homepage_load":
                title = await page.title()
                status = "PASS" if title.strip() else "FAIL"
                screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
                return (
                    TestResult(
                        test_case_id=test_case.test_case_id,
                        status=status,
                        executed_url=page.url,
                        details="Homepage rendered and returned a document title." if status == "PASS" else "Homepage loaded without a usable title.",
                        screenshot_path=screenshot,
                    ),
                    skips,
                )
            case "navigation":
                nav_links = [label for label in site_map.navigation_labels if label]
                status = "PASS" if nav_links else "FAIL"
                screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
                return (
                    TestResult(
                        test_case_id=test_case.test_case_id,
                        status=status,
                        executed_url=page.url,
                        details=f"Found navigation labels: {', '.join(nav_links[:6])}." if status == "PASS" else "No navigation labels were discovered.",
                        screenshot_path=screenshot,
                    ),
                    skips,
                )
            case "product_page":
                if not site_map.product_pages:
                    return (
                        TestResult(
                            test_case_id=test_case.test_case_id,
                            status="SKIPPED",
                            executed_url=page.url,
                            details="No product-like pages were discovered.",
                        ),
                        skips,
                    )
                target = site_map.product_pages[0]
                await page.goto(target, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(800)
                has_content = await page.locator("body").inner_text()
                status = "PASS" if len(has_content.strip()) > 40 else "FAIL"
                screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
                return (
                    TestResult(
                        test_case_id=test_case.test_case_id,
                        status=status,
                        executed_url=target,
                        details="Product page opened with visible content." if status == "PASS" else "Product page opened but content looked incomplete.",
                        screenshot_path=screenshot,
                    ),
                    skips,
                )
            case "search":
                return await self._run_search_test(page, test_case, run_slug)
            case "add_to_cart":
                return await self._run_cart_test(page, site_map, test_case, run_slug, "add"), skips
            case "increase_quantity":
                return await self._run_cart_test(page, site_map, test_case, run_slug, "increase"), skips
            case "decrease_quantity":
                return await self._run_cart_test(page, site_map, test_case, run_slug, "decrease"), skips
            case "broken_links":
                return await self._run_link_validation(page, context, website_url, test_case, run_slug), skips
            case "missing_images":
                return await self._run_image_validation(page, test_case, run_slug), skips
            case "form_validation":
                return await self._run_form_validation(page, test_case, run_slug), skips
            case _:
                return (
                    TestResult(
                        test_case_id=test_case.test_case_id,
                        status="SKIPPED",
                        executed_url=page.url,
                        details=f"No executor implemented for key '{test_case.key}'.",
                    ),
                    skips,
                )

    async def _run_search_test(self, page: Page, test_case: TestCase, run_slug: str) -> tuple[TestResult, list[str]]:
        search_input = page.locator("input[type='search'], input[name*='search' i], input[placeholder*='search' i]").first
        if await search_input.count() == 0:
            return (
                TestResult(
                    test_case_id=test_case.test_case_id,
                    status="SKIPPED",
                    executed_url=page.url,
                    details="No search input was found on the homepage.",
                ),
                [],
            )
        await search_input.fill("burger")
        await search_input.press("Enter")
        await page.wait_for_timeout(1200)
        body_text = await page.locator("body").inner_text()
        status = "PASS" if "burger" in body_text.lower() or "hasil" in body_text.lower() or "search" in page.url.lower() else "FAIL"
        screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
        return (
            TestResult(
                test_case_id=test_case.test_case_id,
                status=status,
                executed_url=page.url,
                details="Search interaction produced a visible response." if status == "PASS" else "Search input accepted text but did not produce an obvious result state.",
                screenshot_path=screenshot,
            ),
            [],
        )

    async def _run_cart_test(
        self,
        page: Page,
        site_map: SiteMap,
        test_case: TestCase,
        run_slug: str,
        mode: str,
    ) -> TestResult:
        target_url = site_map.product_pages[0] if site_map.product_pages else site_map.root_url
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1000)

        if self._page_contains_forbidden_action(await self._visible_button_texts(page)):
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="Potential checkout or payment action detected on page. Test skipped by policy.",
            )

        add_button = page.locator("button, a").filter(has_text=re.compile("add|cart|tambah", re.I)).first
        if await add_button.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="No add-to-cart button was found.",
            )

        await add_button.click(timeout=4000)
        await page.wait_for_timeout(1200)
        if mode == "add":
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="PASS",
                executed_url=page.url,
                details="Add-to-cart interaction was triggered successfully.",
            )

        qty_buttons = page.locator("button, a").filter(
            has_text=re.compile(r"\+|increase|plus|tambah|-|decrease|minus|kurang", re.I)
        )
        if await qty_buttons.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="Quantity controls were not found after adding an item to cart.",
            )

        if mode == "increase":
            target = qty_buttons.filter(has_text=re.compile(r"\+|increase|plus|tambah", re.I)).first
        else:
            target = qty_buttons.filter(has_text=re.compile(r"-|decrease|minus|kurang", re.I)).first
        if await target.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details=f"No {mode.replace('_', ' ')} button was found.",
            )

        await target.click(timeout=4000)
        await page.wait_for_timeout(1000)
        return TestResult(
            test_case_id=test_case.test_case_id,
            status="PASS",
            executed_url=page.url,
            details=f"Quantity {mode} interaction completed without hitting a restricted action.",
        )

    async def _run_link_validation(
        self,
        page: Page,
        context: BrowserContext,
        website_url: str,
        test_case: TestCase,
        run_slug: str,
    ) -> TestResult:
        del context
        hrefs = await page.locator("a[href]").evaluate_all("(nodes) => nodes.map((n) => n.href).filter(Boolean)")
        sample_links = [href for href in hrefs if href.startswith("http")][:8]
        if not sample_links:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=website_url,
                details="No absolute links were available for validation.",
            )

        broken: list[str] = []
        async with httpx.AsyncClient(follow_redirects=True, timeout=10) as client:
            for link in sample_links:
                if self._is_forbidden_url(link):
                    continue
                try:
                    response = await client.get(link)
                    if response.status_code >= 400:
                        broken.append(f"{link} ({response.status_code})")
                except httpx.HTTPError as exc:
                    broken.append(f"{link} ({exc.__class__.__name__})")

        status = "FAIL" if broken else "PASS"
        screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
        return TestResult(
            test_case_id=test_case.test_case_id,
            status=status,
            executed_url=page.url,
            details="Validated sample navigation links." if status == "PASS" else f"Broken links detected: {', '.join(broken[:3])}",
            screenshot_path=screenshot,
        )

    async def _run_image_validation(self, page: Page, test_case: TestCase, run_slug: str) -> TestResult:
        broken_images = await page.locator("img").evaluate_all(
            """(nodes) => nodes
                .filter((img) => !img.complete || img.naturalWidth === 0)
                .map((img) => img.currentSrc || img.src || 'unknown-image')"""
        )
        status = "FAIL" if broken_images else "PASS"
        screenshot = None if status == "PASS" else await self._capture_failure(page, run_slug, test_case.test_case_id)
        return TestResult(
            test_case_id=test_case.test_case_id,
            status=status,
            executed_url=page.url,
            details="All visible images loaded successfully." if status == "PASS" else f"Broken or empty images found: {', '.join(broken_images[:3])}",
            screenshot_path=screenshot,
        )

    async def _run_form_validation(self, page: Page, test_case: TestCase, run_slug: str) -> TestResult:
        forms = page.locator("form")
        if await forms.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="No form was available for validation on the homepage.",
            )

        submit = forms.first.locator("button[type='submit'], input[type='submit']").first
        if await submit.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="A form was found, but no submit control was available for validation.",
            )

        await submit.click(timeout=4000)
        await page.wait_for_timeout(1000)
        body = await page.locator("body").inner_text()
        status = "PASS" if any(word in body.lower() for word in ("required", "wajib", "must", "invalid")) else "SKIPPED"
        screenshot = None if status != "FAIL" else await self._capture_failure(page, run_slug, test_case.test_case_id)
        return TestResult(
            test_case_id=test_case.test_case_id,
            status=status,
            executed_url=page.url,
            details="Validation feedback appeared after submitting an empty form." if status == "PASS" else "Form validation feedback was not clearly detectable.",
            screenshot_path=screenshot,
        )

    async def _capture_failure(self, page: Page, run_slug: str, test_case_id: str) -> str | None:
        try:
            file_path = settings.screenshot_dir / f"{run_slug}_{test_case_id}.png"
            await page.screenshot(path=str(file_path), full_page=True)
            return str(file_path)
        except Error:
            return None

    async def _extract_page_info(self, page: Page):
        title = await page.title()
        url = page.url
        buttons = await page.locator("button, a[role='button']").evaluate_all(
            "(nodes) => nodes.map((n) => (n.innerText || '').trim()).filter(Boolean).slice(0, 12)"
        )
        forms = await page.locator("form").evaluate_all(
            "(nodes) => nodes.map((n, idx) => n.getAttribute('id') || n.getAttribute('name') || `form-${idx + 1}`)"
        )
        inputs = await page.locator("input, textarea, select").evaluate_all(
            "(nodes) => nodes.map((n) => n.getAttribute('name') || n.getAttribute('placeholder') || n.getAttribute('type') || n.tagName.toLowerCase()).filter(Boolean).slice(0, 12)"
        )
        links = await page.locator("a[href]").evaluate_all(
            "(nodes) => nodes.map((n) => n.getAttribute('href')).filter(Boolean).slice(0, 30)"
        )
        nav_labels = await page.locator("nav a, header a").evaluate_all(
            "(nodes) => nodes.map((n) => (n.innerText || '').trim()).filter(Boolean).slice(0, 15)"
        )
        page_type = self._infer_page_type(url, title, buttons)
        notes = []
        if self._page_contains_forbidden_action(buttons):
            notes.append("Restricted checkout or payment controls detected and excluded from test flow.")
        return DiscoveredPage(
            url=url,
            title=title or url,
            page_type=page_type,
            buttons=buttons,
            forms=forms,
            inputs=inputs,
            links=links,
            notes=notes,
        ), nav_labels

    def _infer_page_type(self, url: str, title: str, buttons: Iterable[str]) -> str:
        joined = " ".join([url, title, *buttons]).lower()
        if any(keyword in joined for keyword in ("product", "menu", "detail", "item")):
            return "product"
        if "cart" in joined:
            return "cart"
        if any(keyword in joined for keyword in ("contact", "support")):
            return "contact"
        return "content"

    def _normalize_url(self, url: str) -> str:
        parsed = urlparse(url)
        return parsed._replace(fragment="").geturl().rstrip("/")

    def _should_visit(self, url: str, root_domain: str) -> bool:
        parsed = urlparse(url)
        return parsed.scheme in {"http", "https"} and parsed.netloc == root_domain and not self._is_forbidden_url(url)

    def _is_forbidden_url(self, url: str) -> bool:
        lower = url.lower()
        return any(segment in lower for segment in FORBIDDEN_PATHS)

    def _page_contains_forbidden_action(self, button_texts: Iterable[str]) -> bool:
        normalized = " ".join(button_texts).lower()
        return any(label in normalized for label in FORBIDDEN_BUTTON_PATTERNS)

    async def _visible_button_texts(self, page: Page) -> list[str]:
        return await page.locator("button, a").evaluate_all(
            "(nodes) => nodes.map((n) => (n.innerText || '').trim()).filter(Boolean).slice(0, 20)"
        )
