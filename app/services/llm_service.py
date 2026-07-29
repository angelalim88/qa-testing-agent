from __future__ import annotations

import json
from typing import Any

from langchain_core.prompts import ChatPromptTemplate

from app.config import settings
from app.models.schemas import BugReport, Finding, SiteMap, TestCase

try:
    from langchain_openai import ChatOpenAI
except ImportError:  # pragma: no cover - handled at runtime
    ChatOpenAI = None


class LLMService:
    def __init__(self) -> None:
        self.enabled = bool(settings.openrouter_api_key and ChatOpenAI is not None)
        self.model = None
        if self.enabled:
            self.model = ChatOpenAI(
                api_key=settings.openrouter_api_key,
                model=settings.openrouter_model,
                base_url="https://openrouter.ai/api/v1",
                temperature=0.1,
            )

    async def generate_test_cases(self, site_map: SiteMap, seed_cases: list[TestCase]) -> list[TestCase]:
        if not self.enabled or self.model is None:
            return seed_cases

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a senior QA engineer. Return JSON only with a top-level key named test_cases.",
                ),
                (
                    "user",
                    (
                        "Use this site map to refine or add practical, non-destructive QA test cases.\n"
                        "Allowed actions: browse pages, search, add/remove cart items, quantity changes, validate forms,"
                        " links, images, and loading.\n"
                        "Forbidden actions: checkout, payment, order confirmation, OTP, real transactions, registration.\n"
                        "Keep IDs stable when possible.\n\n"
                        "Site map:\n{site_map}\n\n"
                        "Seed cases:\n{seed_cases}\n\n"
                        "JSON schema for each item:\n"
                        "{{\"test_case_id\":\"TC001\",\"key\":\"homepage_load\",\"title\":\"...\",\"description\":\"...\","
                        "\"expected_result\":\"...\",\"priority\":\"High|Medium|Low\",\"category\":\"...\",\"steps\":[\"...\"]}}"
                    ),
                ),
            ]
        )

        try:
            response = await self.model.ainvoke(
                prompt.format_messages(
                    site_map=site_map.model_dump_json(indent=2),
                    seed_cases=json.dumps([case.model_dump() for case in seed_cases], indent=2),
                )
            )
        except Exception:
            return seed_cases
        try:
            payload = json.loads(response.content)
            cases = [TestCase(**item) for item in payload.get("test_cases", [])]
            return cases or seed_cases
        except (json.JSONDecodeError, TypeError, ValueError):
            return seed_cases

    async def generate_bug_report(self, finding: Finding, fallback: BugReport) -> BugReport:
        if not self.enabled or self.model is None:
            return fallback

        prompt = ChatPromptTemplate.from_messages(
            [
                ("system", "You are a QA lead. Return JSON only."),
                (
                    "user",
                    (
                        "Create a concise bug report from this finding.\n\n"
                        "Finding:\n{finding}\n\n"
                        "Fallback draft:\n{fallback}\n\n"
                        "Return JSON with keys: title, severity, steps_to_reproduce, expected_result,"
                        " actual_result, suggested_fix."
                    ),
                ),
            ]
        )
        try:
            response = await self.model.ainvoke(
                prompt.format_messages(
                    finding=finding.model_dump_json(indent=2),
                    fallback=json.dumps(fallback.model_dump(), indent=2),
                )
            )
        except Exception:
            return fallback
        try:
            payload: dict[str, Any] = json.loads(response.content)
            return fallback.model_copy(
                update={
                    "title": payload.get("title", fallback.title),
                    "severity": payload.get("severity", fallback.severity),
                    "steps_to_reproduce": payload.get("steps_to_reproduce", fallback.steps_to_reproduce),
                    "expected_result": payload.get("expected_result", fallback.expected_result),
                    "actual_result": payload.get("actual_result", fallback.actual_result),
                    "suggested_fix": payload.get("suggested_fix", fallback.suggested_fix),
                }
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            return fallback

    async def resolve_element(
        self,
        purpose: str,
        page_url: str,
        page_title: str,
        candidates: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not self.enabled or self.model is None or not candidates:
            return None

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    (
                        "You select the best UI element candidate for a QA automation agent. "
                        "Return JSON only with keys: uid, confidence, reason. "
                        "If no safe match exists, return {\"uid\": null, \"confidence\": 0, \"reason\": \"...\"}."
                    ),
                ),
                (
                    "user",
                    (
                        "Choose the best candidate for this purpose: {purpose}\n"
                        "Page title: {page_title}\n"
                        "Page URL: {page_url}\n\n"
                        "Rules:\n"
                        "- Prefer visible interactive elements.\n"
                        "- Never choose checkout, payment, confirm order, or registration actions.\n"
                        "- For add_to_cart, order-now style product CTAs are acceptable if they clearly add an item before checkout.\n"
                        "- For search_input, prefer real text/search inputs. Search icons or buttons are only for search_trigger.\n"
                        "- For form_submit, prefer a safe submit action for a non-payment form.\n\n"
                        "Candidates:\n{candidates}"
                    ),
                ),
            ]
        )

        try:
            response = await self.model.ainvoke(
                prompt.format_messages(
                    purpose=purpose,
                    page_title=page_title,
                    page_url=page_url,
                    candidates=json.dumps(candidates, indent=2),
                )
            )
        except Exception:
            return None
        try:
            payload = json.loads(response.content)
            uid = payload.get("uid")
            if not uid:
                return None
            return {
                "uid": str(uid),
                "confidence": payload.get("confidence", 0),
                "reason": payload.get("reason", ""),
            }
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
