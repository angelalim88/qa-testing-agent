from __future__ import annotations

from app.models.schemas import SiteMap, TestCase
from app.services.llm_service import LLMService


class TestCaseAgent:
    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service

    async def run(self, site_map: SiteMap) -> list[TestCase]:
        cases = self._seed_cases(site_map)
        return await self.llm_service.generate_test_cases(site_map, cases)

    def _seed_cases(self, site_map: SiteMap) -> list[TestCase]:
        cases = [
            TestCase(
                test_case_id="TC001",
                key="homepage_load",
                title="Homepage loads successfully",
                description="Verify the homepage responds and renders visible content.",
                expected_result="Homepage is reachable and displays a page title and main content.",
                priority="High",
                category="Smoke",
                steps=["Open the homepage", "Wait for the first render", "Confirm content is visible"],
            ),
            TestCase(
                test_case_id="TC002",
                key="navigation",
                title="Primary navigation is discoverable",
                description="Verify top-level navigation items can be identified.",
                expected_result="Navigation labels are present and usable.",
                priority="High",
                category="Navigation",
                steps=["Open the homepage", "Inspect navigation", "List primary links"],
            ),
            TestCase(
                test_case_id="TC003",
                key="broken_links",
                title="Sample links do not return errors",
                description="Validate a sample of discovered links for HTTP failures.",
                expected_result="Sample links return successful responses.",
                priority="High",
                category="Content",
                steps=["Collect sample links", "Open or request them safely", "Flag any 4xx or 5xx responses"],
            ),
            TestCase(
                test_case_id="TC004",
                key="missing_images",
                title="Visible images load correctly",
                description="Check visible page images for empty or broken states.",
                expected_result="Images render with a non-zero natural width.",
                priority="Medium",
                category="Content",
                steps=["Open the homepage", "Inspect visible images", "Report broken assets"],
            ),
        ]

        next_id = 5
        if site_map.product_pages:
            cases.extend(
                [
                    TestCase(
                        test_case_id=f"TC{next_id:03d}",
                        key="product_page",
                        title="Product page opens correctly",
                        description="Verify at least one product-like page loads with usable content.",
                        expected_result="A product page opens and displays product information.",
                        priority="High",
                        category="Product",
                        steps=["Open a discovered product page", "Validate product content is visible"],
                    ),
                    TestCase(
                        test_case_id=f"TC{next_id + 1:03d}",
                        key="add_to_cart",
                        title="Add item to cart",
                        description="Verify a product can be added to cart without entering checkout flow.",
                        expected_result="Cart interaction succeeds and stops before checkout.",
                        priority="High",
                        category="Cart",
                        steps=["Open a product page", "Click add to cart", "Confirm no restricted path is entered"],
                    ),
                    TestCase(
                        test_case_id=f"TC{next_id + 2:03d}",
                        key="increase_quantity",
                        title="Increase item quantity",
                        description="Verify cart quantity can be increased safely.",
                        expected_result="Quantity increase action works without restricted flow.",
                        priority="Medium",
                        category="Cart",
                        steps=["Add an item to cart", "Click increase quantity", "Confirm the page remains safe"],
                    ),
                    TestCase(
                        test_case_id=f"TC{next_id + 3:03d}",
                        key="decrease_quantity",
                        title="Decrease item quantity",
                        description="Verify cart quantity can be decreased safely.",
                        expected_result="Quantity decrease action works without restricted flow.",
                        priority="Medium",
                        category="Cart",
                        steps=["Add an item to cart", "Click decrease quantity", "Confirm the page remains safe"],
                    ),
                ]
            )
            next_id += 4

        has_search = any("search" in " ".join(page.inputs).lower() for page in site_map.pages)
        if has_search:
            cases.append(
                TestCase(
                    test_case_id=f"TC{next_id:03d}",
                    key="search",
                    title="Search functionality validation",
                    description="Verify the visible search input accepts input and produces a result state.",
                    expected_result="Search interaction updates the page or returns relevant content.",
                    priority="Medium",
                    category="Search",
                    steps=["Find a visible search input", "Submit a query", "Observe a result state"],
                )
            )
            next_id += 1

        if site_map.forms_detected:
            cases.append(
                TestCase(
                    test_case_id=f"TC{next_id:03d}",
                    key="form_validation",
                    title="Form validation feedback appears",
                    description="Verify a safe form surfaces validation feedback when submitted empty.",
                    expected_result="Client-side or server-side validation message is shown.",
                    priority="Medium",
                    category="Forms",
                    steps=["Open a page with a form", "Submit without filling required fields", "Observe validation feedback"],
                )
            )
        return cases
