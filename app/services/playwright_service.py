from __future__ import annotations

import re
from collections import deque
from typing import Any
from typing import Iterable
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import BrowserContext, Error, Page, async_playwright

from app.config import settings
from app.models.schemas import DiscoveredPage, SiteMap, TestCase, TestResult
from app.services.llm_service import LLMService


FORBIDDEN_PATHS = ("/checkout", "/payment", "/pay", "/order-confirmation")
FORBIDDEN_BUTTON_PATTERNS = ("checkout", "pay now", "confirm payment", "place order")


class PlaywrightService:
    def __init__(self, llm_service: LLMService | None = None) -> None:
        self.llm_service = llm_service

    async def discover_site(self, website_url: str) -> tuple[SiteMap, list[str]]:
        parsed_root = urlparse(website_url)
        root_domain = parsed_root.netloc
        queue = deque([website_url])
        visited: set[str] = set()
        skipped_actions: list[str] = []
        pages = []
        navigation_labels: set[str] = set()
        product_pages: list[str] = []
        product_page_set: set[str] = set()
        commerce_pages: list[str] = []
        commerce_page_set: set[str] = set()
        cart_entry_pages: list[str] = []
        cart_entry_page_set: set[str] = set()
        forms_detected: set[str] = set()

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=False)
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
                        if self._is_product_detail_url(page_info.url):
                            self._remember_product_page(product_pages, product_page_set, page_info.url)
                        elif page_info.page_type == "product":
                            self._remember_product_page(product_pages, product_page_set, page_info.url)
                        if page_info.route_role in {"commerce", "menu", "product_detail"}:
                            self._remember_url(commerce_pages, commerce_page_set, page_info.url)
                        if self._page_has_cart_entry_signal(page_info):
                            self._remember_url(cart_entry_pages, cart_entry_page_set, page_info.url)
                        for product_link in page_info.product_links:
                            next_product_url = urljoin(current_url, product_link)
                            if self._should_visit(next_product_url, root_domain):
                                self._remember_product_page(product_pages, product_page_set, next_product_url)
                                self._remember_url(commerce_pages, commerce_page_set, current_url)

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
            commerce_pages=commerce_pages,
            cart_entry_pages=cart_entry_pages,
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
            browser = await playwright.chromium.launch(headless=False)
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

        if test_case.key == "homepage_load":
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
        if test_case.key == "navigation":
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
        if test_case.key == "product_page":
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
        if test_case.key == "search":
            return await self._run_search_test(page, site_map, test_case, run_slug)
        if test_case.key == "add_to_cart":
            return await self._run_cart_test(page, site_map, test_case, run_slug, "add"), skips
        if test_case.key == "increase_quantity":
            return await self._run_cart_test(page, site_map, test_case, run_slug, "increase"), skips
        if test_case.key == "decrease_quantity":
            return await self._run_cart_test(page, site_map, test_case, run_slug, "decrease"), skips
        if test_case.key == "broken_links":
            return await self._run_link_validation(page, context, website_url, test_case, run_slug), skips
        if test_case.key == "missing_images":
            return await self._run_image_validation(page, test_case, run_slug), skips
        if test_case.key == "form_validation":
            return await self._run_form_validation(page, site_map, test_case, run_slug), skips
        return (
            TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details=f"No executor implemented for key '{test_case.key}'.",
            ),
            skips,
        )

    async def _run_search_test(
        self,
        page: Page,
        site_map: SiteMap,
        test_case: TestCase,
        run_slug: str,
    ) -> tuple[TestResult, list[str]]:
        search_input, resolution_reason = await self._resolve_search_input(page)
        if search_input is None:
            search_page = self._find_search_page(site_map)
            if search_page and search_page != page.url:
                await page.goto(search_page, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(800)
                search_input, resolution_reason = await self._resolve_search_input(page)
        if search_input is None:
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
        detail = "Search interaction produced a visible response." if status == "PASS" else "Search input accepted text but did not produce an obvious result state."
        if resolution_reason:
            detail = f"{detail} LLM-assisted selector: {resolution_reason}"
        return (
            TestResult(
                test_case_id=test_case.test_case_id,
                status=status,
                executed_url=page.url,
                details=detail,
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
        target_url = self._preferred_cart_target(site_map)
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1000)
        navigation_note = await self._prepare_cart_surface(page, site_map)

        if self._page_contains_forbidden_action(await self._visible_button_texts(page)):
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="Potential checkout or payment action detected on page. Test skipped by policy.",
            )

        add_button = page.locator("#add-to-cart, button, a").filter(has_text=re.compile("add|cart|tambah", re.I)).first
        resolution_reason = ""
        if await add_button.count() == 0:
            resolved = await self._resolve_interactive_element(
                page,
                purpose="add_to_cart",
                selector="button, a, [role='button'], input[type='button'], input[type='submit']",
            )
            if resolved is not None:
                add_button, resolution_reason = resolved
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
            details = "Add-to-cart interaction was triggered successfully."
            if navigation_note:
                details = f"{details} {navigation_note}"
            if resolution_reason:
                details = f"{details} LLM-assisted selector: {resolution_reason}"
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="PASS",
                executed_url=page.url,
                details=details,
            )

        if mode == "increase":
            target = page.locator("#button-add, button.button-add, .quantity-wrapper .button-add").first
        else:
            target = page.locator("#button-min, button.button-min, .quantity-wrapper .button-min").first
        if await target.count() == 0:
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
        details = f"Quantity {mode} interaction completed without hitting a restricted action."
        if navigation_note:
            details = f"{details} {navigation_note}"
        return TestResult(
            test_case_id=test_case.test_case_id,
            status="PASS",
            executed_url=page.url,
            details=details,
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

    async def _run_form_validation(self, page: Page, site_map: SiteMap, test_case: TestCase, run_slug: str) -> TestResult:
        target_url = self._find_form_page(site_map) or page.url or site_map.root_url
        if target_url != page.url:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(800)

        forms = page.locator("form")
        if await forms.count() == 0:
            return TestResult(
                test_case_id=test_case.test_case_id,
                status="SKIPPED",
                executed_url=page.url,
                details="No form was available for validation on the homepage.",
            )

        submit = forms.first.locator("button[type='submit'], input[type='submit']").first
        resolution_reason = ""
        if await submit.count() == 0:
            resolved = await self._resolve_interactive_element(
                page,
                purpose="form_submit",
                selector="form button, form input[type='submit'], form input[type='button'], button, input[type='submit']",
            )
            if resolved is not None:
                submit, resolution_reason = resolved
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
        details = "Validation feedback appeared after submitting an empty form." if status == "PASS" else "Form validation feedback was not clearly detectable."
        if resolution_reason:
            details = f"{details} LLM-assisted selector: {resolution_reason}"
        return TestResult(
            test_case_id=test_case.test_case_id,
            status=status,
            executed_url=page.url,
            details=details,
            screenshot_path=screenshot,
        )

    async def _resolve_search_input(self, page: Page) -> tuple[Any | None, str]:
        search_input = page.locator("input[type='search'], input[name*='search' i], input[placeholder*='search' i]").first
        if await search_input.count() > 0:
            return search_input, ""

        resolved = await self._resolve_interactive_element(
            page,
            purpose="search_input",
            selector="input, textarea",
        )
        if resolved is not None:
            return resolved

        search_trigger = page.locator("button, a, [role='button']").filter(has_text=re.compile("search|cari", re.I)).first
        if await search_trigger.count() == 0:
            resolved_trigger = await self._resolve_interactive_element(
                page,
                purpose="search_trigger",
                selector="button, a, [role='button']",
            )
            if resolved_trigger is not None:
                search_trigger, _ = resolved_trigger
        if await search_trigger.count() > 0:
            await search_trigger.click(timeout=4000)
            await page.wait_for_timeout(800)
            search_input = page.locator("input[type='search'], input[name*='search' i], input[placeholder*='search' i']").first
            if await search_input.count() > 0:
                return search_input, "opened a search trigger before locating the input"
            resolved = await self._resolve_interactive_element(
                page,
                purpose="search_input",
                selector="input, textarea",
            )
            if resolved is not None:
                return resolved
        return None, ""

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
        buttons = await page.locator("button, a, [role='button']").evaluate_all(
            "(nodes) => nodes.map((n) => (n.innerText || '').trim()).filter(Boolean).slice(0, 20)"
        )
        forms = await page.locator("form").evaluate_all(
            "(nodes) => nodes.map((n, idx) => n.getAttribute('id') || n.getAttribute('name') || `form-${idx + 1}`)"
        )
        inputs = await page.locator("input, textarea, select").evaluate_all(
            "(nodes) => nodes.map((n) => n.getAttribute('name') || n.getAttribute('placeholder') || n.getAttribute('type') || n.tagName.toLowerCase()).filter(Boolean).slice(0, 12)"
        )
        links = await page.locator("a[href]").evaluate_all(
            "(nodes) => nodes.map((n) => n.getAttribute('href')).filter(Boolean).slice(0, 120)"
        )
        product_links = [link for link in links if self._is_product_detail_url(urljoin(url, link))]
        nav_labels = await page.locator("nav a, header a").evaluate_all(
            "(nodes) => nodes.map((n) => (n.innerText || '').trim()).filter(Boolean).slice(0, 15)"
        )
        page_type = self._infer_page_type(url, title, buttons)
        route_role = self._infer_route_role(url, title, buttons, links, product_links, inputs)
        notes = []
        component_hints = []
        if product_links:
            component_hints.append(f"Declared {len(product_links)} product-detail links during discovery.")
        add_cta_count = await page.locator("button, a, [role='button']").filter(has_text=re.compile(r"add to cart|^add$|tambah", re.I)).count()
        if add_cta_count:
            component_hints.append("Detected an Add To Cart call-to-action on this page.")
        menu_trigger_count = await page.locator("button, a, [role='button']").filter(
            has_text=re.compile(r"menu|order now|view menu|order", re.I)
        ).count()
        if menu_trigger_count:
            component_hints.append("Detected a menu or order trigger on this page.")
        if any("search" in value.lower() for value in inputs):
            component_hints.append("Detected a search input on this page.")
        if self._page_contains_forbidden_action(buttons):
            notes.append("Restricted checkout or payment controls detected and excluded from test flow.")
        return DiscoveredPage(
            url=url,
            title=title or url,
            page_type=page_type,
            route_role=route_role,
            buttons=buttons,
            forms=forms,
            inputs=inputs,
            links=links,
            product_links=product_links,
            component_hints=component_hints,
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

    async def _resolve_interactive_element(
        self,
        page: Page,
        purpose: str,
        selector: str,
    ) -> tuple[Any, str] | None:
        if self.llm_service is None:
            return None

        candidates = await self._collect_candidates(page, selector)
        resolution = await self.llm_service.resolve_element(
            purpose=purpose,
            page_url=page.url,
            page_title=await page.title(),
            candidates=candidates,
        )
        if not resolution:
            return None

        resolved = page.locator(f'[data-qa-agent-id="{resolution["uid"]}"]').first
        if await resolved.count() == 0:
            return None
        return resolved, resolution.get("reason", "")

    async def _collect_candidates(self, page: Page, selector: str, limit: int = 20) -> list[dict[str, Any]]:
        return await page.locator(selector).evaluate_all(
            """
            (nodes, limit) => {
                const visibleNodes = nodes.filter((node) => {
                    const rects = node.getClientRects();
                    return Boolean(rects.length || node.offsetWidth || node.offsetHeight);
                });
                return visibleNodes.slice(0, limit).map((node, idx) => {
                    const uid = `qa-agent-${Date.now()}-${idx}`;
                    node.setAttribute("data-qa-agent-id", uid);
                    return {
                        uid,
                        tag: node.tagName.toLowerCase(),
                        text: (node.innerText || node.textContent || "").trim().slice(0, 120),
                        type: node.getAttribute("type") || "",
                        name: node.getAttribute("name") || "",
                        placeholder: node.getAttribute("placeholder") || "",
                        aria_label: node.getAttribute("aria-label") || "",
                        role: node.getAttribute("role") || "",
                        href: node.getAttribute("href") || "",
                        id: node.getAttribute("id") || "",
                        class_name: node.getAttribute("class") || "",
                    };
                });
            }
            """,
            limit,
        )

    def _find_search_page(self, site_map: SiteMap) -> str | None:
        for page in site_map.pages:
            joined_inputs = " ".join(page.inputs).lower()
            if "search" in joined_inputs or "cari" in joined_inputs:
                return page.url
        return None

    def _find_form_page(self, site_map: SiteMap) -> str | None:
        for page in site_map.pages:
            if page.forms and not self._is_forbidden_url(page.url):
                return page.url
        return None

    def _remember_url(self, urls: list[str], url_set: set[str], url: str) -> None:
        normalized = self._normalize_url(url)
        if normalized in url_set:
            return
        url_set.add(normalized)
        urls.append(url)

    def _remember_product_page(self, product_pages: list[str], product_page_set: set[str], url: str) -> None:
        normalized = self._normalize_url(url)
        if normalized in product_page_set:
            return
        product_page_set.add(normalized)
        if self._is_product_detail_url(url):
            product_pages.insert(0, url)
            return
        product_pages.append(url)

    def _is_product_detail_url(self, url: str) -> bool:
        return "/products/" in url.lower()

    def _preferred_product_target(self, site_map: SiteMap) -> str:
        for url in site_map.product_pages:
            if self._is_product_detail_url(url):
                return url
        return site_map.product_pages[0] if site_map.product_pages else site_map.root_url

    def _preferred_cart_target(self, site_map: SiteMap) -> str:
        scored: list[tuple[int, str]] = []
        page_lookup = {self._normalize_url(page.url): page for page in site_map.pages}
        candidate_urls = []
        candidate_urls.extend(site_map.cart_entry_pages)
        candidate_urls.extend(site_map.commerce_pages)
        candidate_urls.extend(site_map.product_pages)
        candidate_urls.append(site_map.root_url)
        seen: set[str] = set()
        for url in candidate_urls:
            normalized = self._normalize_url(url)
            if normalized in seen:
                continue
            seen.add(normalized)
            page = page_lookup.get(normalized)
            score = 0
            if page is not None:
                if page.route_role == "product_detail":
                    score += 10
                elif page.route_role in {"commerce", "menu"}:
                    score += 7
                if self._page_has_cart_entry_signal(page):
                    score += 8
                if page.product_links:
                    score += 6
                if any("add to cart" in hint.lower() for hint in page.component_hints):
                    score += 8
            lowered = url.lower()
            if any(token in lowered for token in ("/products/", "/product/", "/menu", "/order", "/deals", "/pizza")):
                score += 4
            scored.append((score, url))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[0][1] if scored else site_map.root_url

    async def _prepare_cart_surface(self, page: Page, site_map: SiteMap) -> str:
        if await self._page_has_live_add_to_cart(page):
            return ""

        if await self._click_menu_or_order_trigger(page):
            if await self._page_has_live_add_to_cart(page):
                return "Opened a menu or order surface before cart interaction."
            if await self._open_product_detail_from_listing(page):
                return "Opened a product detail after activating a menu or order surface."

        if self._is_product_detail_url(page.url):
            return ""

        if await self._open_product_detail_from_listing(page):
            return "Entered a product detail page from the discovered component inventory."

        for candidate_url in site_map.cart_entry_pages + site_map.commerce_pages + site_map.product_pages:
            if self._normalize_url(candidate_url) == self._normalize_url(page.url):
                continue
            await page.goto(candidate_url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(1000)
            if await self._page_has_live_add_to_cart(page):
                return "Opened a declared commerce route before cart interaction."
            if await self._click_menu_or_order_trigger(page):
                if await self._page_has_live_add_to_cart(page):
                    return "Opened a menu or order surface before cart interaction."
            if await self._open_product_detail_from_listing(page):
                return "Opened a declared product detail page before cart interaction."
        return ""

    async def _open_product_detail_from_listing(self, page: Page) -> bool:
        product_link = page.locator('a[href*="/products/"], a[href*="/product/"]').first
        if await product_link.count() == 0:
            return False
        await product_link.click(timeout=4000)
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(1000)
        return self._is_product_detail_url(page.url) or await self._page_has_live_add_to_cart(page)

    async def _click_menu_or_order_trigger(self, page: Page) -> bool:
        trigger = page.locator("button, a, [role='button']").filter(
            has_text=re.compile(r"^menu$|order now|view menu|shop now|pesan|order", re.I)
        ).first
        if await trigger.count() == 0:
            return False
        await trigger.click(timeout=4000)
        await page.wait_for_timeout(1200)
        return True

    async def _page_has_live_add_to_cart(self, page: Page) -> bool:
        return await page.locator("#add-to-cart, button, a, [role='button']").filter(
            has_text=re.compile(r"add to cart|^add$|tambah", re.I)
        ).count() > 0

    def _page_has_cart_entry_signal(self, page: DiscoveredPage) -> bool:
        joined = " ".join(page.buttons + page.component_hints).lower()
        return any(token in joined for token in ("add to cart", "order now", "view menu", "menu", "add"))

    def _infer_route_role(
        self,
        url: str,
        title: str,
        buttons: list[str],
        links: list[str],
        product_links: list[str],
        inputs: list[str],
    ) -> str:
        joined = " ".join([url, title, *buttons, *inputs]).lower()
        if self._is_product_detail_url(url):
            return "product_detail"
        if product_links:
            return "menu"
        if any(token in joined for token in ("add to cart", "order now", "view menu", "deals")):
            return "commerce"
        if any(token in joined for token in ("menu", "pizza", "order", "promo")) and any(
            token in " ".join(links).lower() for token in ("menu", "deals", "order", "product")
        ):
            return "commerce"
        return "content"
