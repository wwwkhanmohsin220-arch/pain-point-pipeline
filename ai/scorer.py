"""Multi-Dimensional Scorer for the Universal Pain-Point Mining Pipeline.

Evaluates validated pain points and calculates:
1. pain_score (0-100): Problem severity, blocker level, emotional friction, and frequency.
2. automation_potential (0-100): Feasibility of automating with code, scripts, APIs, webhooks, or AI agents.
3. opportunity_score (0-100): Synthesized commercial/market viability rank.

Supports Gemini Flash LLM with unified extraction reuse, adaptive 15 RPM rate limiting,
and an intelligent zero-key heuristic scoring engine.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import warnings
warnings.filterwarnings("ignore", category=FutureWarning)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import google.generativeai as genai
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

from ai.prompts.extraction_scoring_prompt import (
    EXTRACTION_SCORING_SYSTEM_PROMPT,
    format_extraction_scoring_prompt,
)
from ai.rate_limiter import get_rate_limiter


@dataclass
class ScoringResult:
    """Standardized output of the multi-dimensional scoring layer."""
    pain_score: int
    automation_potential: int
    opportunity_score: int
    score_breakdown: Dict[str, int] = field(default_factory=dict)
    reasoning: str = ""
    engine: str = "heuristic"  # "gemini" or "heuristic"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pain_score": self.pain_score,
            "automation_potential": self.automation_potential,
            "opportunity_score": self.opportunity_score,
            "score_breakdown": self.score_breakdown,
            "reasoning": self.reasoning,
            "engine": self.engine,
        }


class OpportunityScorer:
    """Calculates multi-dimensional scores for software and workflow pain points."""

    CATEGORY_WEIGHTS = {
        "Automation Need": 95,
        "Manual Workflow": 90,
        "Missing Integration": 85,
        "Software Gap": 85,
        "Bug": 80,
        "Feature Request": 70,
        "Noise": 0,
    }

    SEVERITY_SIGNALS = [
        r"\b(dealbreaker|critical|blocker|blocking|fatal|nightmare|disaster)\b",
        r"\b(crash(es|ing)?|freeze(s|ing)?|data\s*loss|corrupt(ed|ion)?)\b",
        r"\b(hours\s*lost|days\s*wasted|costing\s*money|losing\s*clients)\b",
        r"\b(impossible\s*to|can't\s*work|cannot\s*proceed|broken\s*entirely)\b",
    ]

    AUTOMATION_BOOST_SIGNALS = [
        r"\b(api|webhook|json|csv|database|sql|cron|script|python|bot)\b",
        r"\b(automat(e|ion|ed)|sync(ing)?|export|import|scrape|scraper|scraping)\b",
        r"\b(repetitive|formula|format|extract(ing)?|schedule)\b",
    ]

    MANUAL_PENALTY_SIGNALS = [
        r"\b(hardware|physical|in[\s-]person|phone\s*call|negotiat(e|ion))\b",
        r"\b(creative\s*design|artistic|taste|interview|meeting)\b",
    ]

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
    ) -> None:
        if api_key == "disabled":
            self.api_key = None
            self.client_available = False
        else:
            self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
            self.client_available = False
        self.model_name = model_name or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        self._model = None
        self._rate_limiter = get_rate_limiter()

        if self.api_key and HAS_GENAI:
            try:
                genai.configure(api_key=self.api_key)
                self._model = genai.GenerativeModel(
                    model_name=self.model_name,
                    system_instruction=EXTRACTION_SCORING_SYSTEM_PROMPT,
                    generation_config={
                        "response_mime_type": "application/json",
                        "temperature": 0.1,
                    },
                )
                self.client_available = True
            except Exception as e:
                print(f"[OpportunityScorer] Note: Gemini initialization failed ({e}), using heuristic engine.")
                self.client_available = False

    def score(
        self,
        record: Dict[str, Any],
        category: str = "Feature Request",
        problem_statement: Optional[str] = None,
        evidence: Optional[str] = None,
        extraction_result: Optional[Any] = None,
        detection_result: Optional[Any] = None,
    ) -> ScoringResult:
        """Calculate pain_score, automation_potential, and opportunity_score."""
        # 1. Short-circuit: Noise or non-pain records get 0 scores
        if category == "Noise" or (detection_result is not None and not getattr(detection_result, "is_pain_point", True)):
            return ScoringResult(
                pain_score=0,
                automation_potential=0,
                opportunity_score=0,
                score_breakdown={
                    "severity": 0,
                    "emotional_urgency": 0,
                    "frequency": 0,
                    "technical_feasibility": 0,
                },
                reasoning="Classified as Noise. Scores assigned to 0.",
                engine=getattr(detection_result, "engine", "heuristic") if detection_result else "heuristic",
            )

        # 2. Optimization: If ProblemExtractor already called Gemini in a unified pass,
        # directly reuse the generated scores without making a duplicate API call!
        if extraction_result and getattr(extraction_result, "raw_response", None):
            raw = extraction_result.raw_response
            if "pain_score" in raw and "automation_potential" in raw and "opportunity_score" in raw:
                return ScoringResult(
                    pain_score=int(raw["pain_score"]),
                    automation_potential=int(raw["automation_potential"]),
                    opportunity_score=int(raw["opportunity_score"]),
                    score_breakdown=raw.get("score_breakdown", {}),
                    reasoning=raw.get("reasoning", "Evaluated via unified Gemini Flash extraction & scoring."),
                    engine="gemini",
                )

        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()
        detected_signals = getattr(detection_result, "detected_signals", []) if detection_result else []

        # 3. Standalone Gemini API scoring if client is available and circuit is healthy
        bypass_gemini = (
            self._rate_limiter.should_bypass_gemini()
            or self.api_key == "disabled"
            or not self.client_available
            or not self._model
        )

        if not bypass_gemini:
            gemini_result = self._score_gemini(
                title=title,
                text=text,
                category=category,
                source=source,
                detected_signals=detected_signals,
            )
            if gemini_result is not None:
                return gemini_result

        # 4. Fallback to Heuristic Zero-Key Scoring Engine
        return self._score_heuristic(
            record=record,
            category=category,
            problem_statement=problem_statement,
            evidence=evidence,
            detected_signals=detected_signals,
        )

    def _score_gemini(
        self,
        title: str,
        text: str,
        category: str,
        source: str,
        detected_signals: List[str],
    ) -> Optional[ScoringResult]:
        """Execute standalone scoring call via Gemini Flash with rate limiting."""
        max_retries = 2
        for attempt in range(max_retries):
            if self._rate_limiter.should_bypass_gemini():
                break

            try:
                self._rate_limiter.wait()
                prompt = format_extraction_scoring_prompt(
                    title=title,
                    text=text,
                    category=category,
                    source=source,
                    detected_signals=detected_signals,
                )
                response = self._model.generate_content(prompt)
                parsed = json.loads(response.text)

                return ScoringResult(
                    pain_score=int(parsed.get("pain_score", 50)),
                    automation_potential=int(parsed.get("automation_potential", 50)),
                    opportunity_score=int(parsed.get("opportunity_score", 50)),
                    score_breakdown=parsed.get("score_breakdown", {}),
                    reasoning=str(parsed.get("reasoning", "Evaluated by Gemini Flash.")),
                    engine="gemini",
                )
            except Exception as e:
                err_str = str(e)
                self._rate_limiter.handle_429_backoff(attempt, error_message=err_str)
                if self._rate_limiter.is_circuit_broken():
                    break
                print(f"[OpportunityScorer] Gemini call error: {e}")
                break
        return None


    def _score_heuristic(
        self,
        record: Dict[str, Any],
        category: str,
        problem_statement: Optional[str],
        evidence: Optional[str],
        detected_signals: List[str],
    ) -> ScoringResult:
        """Calibrated mathematical heuristic scoring engine."""
        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        full_content = f"{title} {text}".lower()

        # 1. Compute Pain Score (0–100)
        # Base pain by category
        category_pain_bases = {
            "Bug": 65,
            "Software Gap": 65,
            "Missing Integration": 60,
            "Manual Workflow": 55,
            "Automation Need": 55,
            "Feature Request": 50,
            "Noise": 0,
        }
        pain = category_pain_bases.get(category, 50)

        # Severity boosts
        for pat in self.SEVERITY_SIGNALS:
            if re.search(pat, full_content, re.IGNORECASE):
                pain += 8

        # Emotional intensity cues (exclamation marks, uppercase emphasis)
        exclamation_count = full_content.count("!")
        if exclamation_count >= 2:
            pain += 6
        elif exclamation_count == 1:
            pain += 3

        # Length / detail investment boost (detailed crash logs or long complaints reflect high investment)
        if len(text) > 600:
            pain += 5

        pain_score = max(10, min(95, pain))

        # 2. Compute Automation Potential (0–100)
        category_auto_bases = {
            "Automation Need": 90,
            "Manual Workflow": 85,
            "Missing Integration": 80,
            "Software Gap": 70,
            "Bug": 65,
            "Feature Request": 60,
            "Noise": 0,
        }
        auto = category_auto_bases.get(category, 60)

        for pat in self.AUTOMATION_BOOST_SIGNALS:
            if re.search(pat, full_content, re.IGNORECASE):
                auto += 5

        for pat in self.MANUAL_PENALTY_SIGNALS:
            if re.search(pat, full_content, re.IGNORECASE):
                auto -= 15

        automation_potential = max(10, min(95, auto))

        # 3. Compute Engagement Boost (0–100)
        metadata = record.get("metadata") or {}
        engagement_count = 0
        for key in ["num_comments", "num_likes", "points", "comments_count", "answer_count", "score"]:
            val = metadata.get(key)
            if isinstance(val, (int, float)) and val > 0:
                engagement_count += int(val)
        
        # Reactions dict on GitHub
        reactions = metadata.get("reactions")
        if isinstance(reactions, dict):
            for k, v in reactions.items():
                if isinstance(v, (int, float)) and k != "total_count":
                    engagement_count += int(v)

        engagement_boost = min(100, int(math.log2(1 + engagement_count) * 15)) if engagement_count > 0 else 30

        # 4. Synthesize Final Opportunity Score (0–100)
        cat_weight = self.CATEGORY_WEIGHTS.get(category, 70)
        raw_opportunity = (
            0.45 * pain_score
            + 0.35 * automation_potential
            + 0.10 * cat_weight
            + 0.10 * engagement_boost
        )
        opportunity_score = max(0, min(100, int(round(raw_opportunity))))

        breakdown = {
            "severity": min(100, pain_score + 5),
            "emotional_urgency": min(100, max(20, pain_score - 10)),
            "frequency": 60,
            "technical_feasibility": automation_potential,
        }

        reasoning = (
            f"Heuristic score calibrated for {category}: pain={pain_score} based on friction signals, "
            f"automation_potential={automation_potential} based on technical suitability."
        )

        return ScoringResult(
            pain_score=pain_score,
            automation_potential=automation_potential,
            opportunity_score=opportunity_score,
            score_breakdown=breakdown,
            reasoning=reasoning,
            engine="heuristic",
        )
