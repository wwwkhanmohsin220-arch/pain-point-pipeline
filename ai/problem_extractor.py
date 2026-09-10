"""Problem Statement and Evidence Extractor for the Universal Pain-Point Mining Pipeline.

Transforms messy, rambling complaints, bug reports, and forum discussions into
crisp, professional 1-2 sentence problem statements and extracts direct verbatim evidence.
Supports Gemini Flash LLM with integrated rate limiting (15 RPM) and automatic
fallback to a high-precision heuristic rule engine.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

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
from ai.semantic_model import SemanticEngine


@dataclass
class ProblemExtractionResult:
    """Standardized output of the problem and evidence extraction layer."""
    problem_statement: Optional[str]
    evidence: Optional[str]
    confidence: float = 0.85
    engine: str = "heuristic"  # "gemini" or "heuristic"
    raw_response: Optional[Dict[str, Any]] = field(default=None, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "problem_statement": self.problem_statement,
            "evidence": self.evidence,
            "confidence": round(self.confidence, 3),
            "engine": self.engine,
        }


class ProblemExtractor:
    """Extracts objective problem statements and verbatim evidence quotes."""

    # Heuristic sentence ranking cues
    PROBLEM_INDICATORS = [
        r"\b(cannot|can't|unable\s*to|fails?\s*to|failed|failing)\b",
        r"\b(broken|buggy|defect|error|exception|crashes?|freezes?)\b",
        r"\b(frustrat(ed|ing)|annoy(ed|ing)|struggl(e|ing)|hate)\b",
        r"\b(manually|manual\s*process|by\s*hand|repetitive|time[\s-]consuming)\b",
        r"\b(missing|no\s*way\s*to|lack\s*of|wish\s*there\s*was|need\s*a\s*way)\b",
        r"\b(connector|layout|alignment|inconsistent|render(ing)?)\b",
        r"\b(workaround|clutter|confusion|bottleneck)\b",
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
                print(f"[ProblemExtractor] Note: Gemini initialization failed ({e}), using heuristic engine.")
                self.client_available = False

    def extract(
        self,
        record: Dict[str, Any],
        category: str = "Feature Request",
        detection: Optional[Any] = None,
    ) -> ProblemExtractionResult:
        """Extract a crisp problem statement and verbatim evidence for a record."""
        # 1. Short-circuit: Non-pain points or Noise records do not require extraction
        if category == "Noise" or (detection is not None and not getattr(detection, "is_pain_point", True)):
            return ProblemExtractionResult(
                problem_statement=None,
                evidence=None,
                confidence=1.0,
                engine=getattr(detection, "engine", "heuristic") if detection else "heuristic",
            )

        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()
        detected_signals = getattr(detection, "detected_signals", []) if detection else []

        # 2. Try Gemini LLM extraction if circuit is healthy and client available
        bypass_gemini = (
            self._rate_limiter.should_bypass_gemini()
            or self.api_key == "disabled"
            or not self.client_available
            or not self._model
        )

        if not bypass_gemini:
            result = self._extract_gemini(
                title=title,
                text=text,
                category=category,
                source=source,
                detected_signals=detected_signals,
            )
            if result is not None:
                return result

        # 3. Fallback to Hybrid Semantic + Heuristic Extraction Engine (100% offline)
        return self._extract_heuristic(
            title=title,
            text=text,
            category=category,
            detected_signals=detected_signals,
        )

    def extract_and_score(
        self,
        record: Dict[str, Any],
        category: str = "Feature Request",
        detection: Optional[Any] = None,
    ) -> Tuple[ProblemExtractionResult, Dict[str, Any]]:
        """Single Gemini API call producing both problem extraction and full scoring data.
        
        Returns a tuple of (ProblemExtractionResult, raw_scoring_dict).
        """
        # Short-circuit for Noise
        if category == "Noise" or (detection is not None and not getattr(detection, "is_pain_point", True)):
            extraction = ProblemExtractionResult(
                problem_statement=None,
                evidence=None,
                confidence=1.0,
                engine=getattr(detection, "engine", "heuristic") if detection else "heuristic",
            )
            scoring_dict = {
                "pain_score": 0,
                "automation_potential": 0,
                "opportunity_score": 0,
                "score_breakdown": {
                    "severity": 0,
                    "emotional_urgency": 0,
                    "frequency": 0,
                    "technical_feasibility": 0,
                },
                "reasoning": "Filtered out as Noise.",
            }
            return extraction, scoring_dict

        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()
        detected_signals = getattr(detection, "detected_signals", []) if detection else []

        # Check circuit breaker before calling Gemini
        bypass_gemini = (
            self._rate_limiter.should_bypass_gemini()
            or self.api_key == "disabled"
            or not self.client_available
            or not self._model
        )

        if not bypass_gemini:
            result = self._extract_gemini(
                title=title,
                text=text,
                category=category,
                source=source,
                detected_signals=detected_signals,
            )
            if result is not None and result.raw_response:
                return result, result.raw_response

        # Fallback extraction
        extraction = self._extract_heuristic(
            title=title,
            text=text,
            category=category,
            detected_signals=detected_signals,
        )
        return extraction, {}

    def _extract_gemini(
        self,
        title: str,
        text: str,
        category: str,
        source: str,
        detected_signals: List[str],
    ) -> Optional[ProblemExtractionResult]:
        """Execute extraction via Gemini Flash LLM."""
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

                statement = parsed.get("problem_statement")
                evidence = parsed.get("evidence")

                if statement and evidence:
                    return ProblemExtractionResult(
                        problem_statement=statement,
                        evidence=evidence,
                        confidence=0.92,
                        engine="gemini",
                        raw_response=parsed,
                    )
            except Exception as e:
                err_str = str(e)
                self._rate_limiter.handle_429_backoff(attempt, error_message=err_str)
                if self._rate_limiter.is_circuit_broken():
                    break
                print(f"[ProblemExtractor] Gemini call error: {e}")
                break
        return None

    def _extract_heuristic(
        self,
        title: str,
        text: str,
        category: str,
        detected_signals: List[str],
    ) -> ProblemExtractionResult:
        """Hybrid offline problem extractor using local SentenceTransformers ranking."""
        full_content = f"{title}. {text}".strip()
        # Split into individual clean candidate sentences
        raw_sentences = re.split(r"(?<=[.!?\n])\s+", full_content)
        sentences = [
            s.strip()
            for s in raw_sentences
            if len(s.strip()) > 15
            and not s.strip().startswith("```")
            and not s.strip().startswith("http")
            and not s.strip().startswith("|")
        ]

        if not sentences:
            clean_title = re.sub(r"^(issue\s*#?\d+:?\s*|bug:?\s*|feat(ure)?:?\s*)", "", title, flags=re.IGNORECASE).strip()
            return ProblemExtractionResult(
                problem_statement=clean_title if clean_title else "Unspecified software or workflow friction.",
                evidence=clean_title if clean_title else "No text provided.",
                confidence=0.60,
                engine="heuristic",
            )

        # 1. Rank candidate sentences using local SentenceTransformers Semantic Engine
        semantic_engine = SemanticEngine.get_instance()
        best_sentence = sentences[0]
        engine_name = "heuristic"

        if semantic_engine.available:
            ranked_sentences = semantic_engine.rank_sentences_by_relevance(
                sentences,
                target_category=category,
            )
            if ranked_sentences:
                best_sentence = ranked_sentences[0][0]
                engine_name = "semantic"
        else:
            # Fallback regex ranking
            max_score = -1
            for sent in sentences:
                score = 0
                for pat in self.PROBLEM_INDICATORS:
                    if re.search(pat, sent, re.IGNORECASE):
                        score += 2
                for sig in detected_signals:
                    if sig.lower() in sent.lower():
                        score += 3
                if score > max_score:
                    max_score = score
                    best_sentence = sent

        # 2. Formulate authentic, crisp Problem Statement (no canned template strings)
        clean_title = re.sub(r"^(issue\s*#?\d+:?\s*|bug:?\s*|feat(ure)?:?\s*)", "", title, flags=re.IGNORECASE).strip()
        clean_best = best_sentence.rstrip(".")

        if clean_title and len(clean_title) >= 20:
            if clean_title.lower() in clean_best.lower():
                problem_statement = f"{clean_best}."
            elif clean_best.lower() in clean_title.lower():
                problem_statement = f"{clean_title}."
            else:
                problem_statement = f"{clean_title}: {clean_best}."
        else:
            problem_statement = f"{clean_best}."

        # Ensure problem statement does not exceed 250 characters
        if len(problem_statement) > 250:
            problem_statement = problem_statement[:247] + "..."

        # 3. Formulate Evidence
        # Evidence must be a verbatim excerpt containing either a detected signal or the top grievance sentence
        evidence_candidate = best_sentence
        for sent in sentences:
            for sig in detected_signals:
                if sig.lower() in sent.lower():
                    evidence_candidate = sent
                    break

        if len(evidence_candidate) > 220:
            evidence_candidate = evidence_candidate[:217] + "..."

        return ProblemExtractionResult(
            problem_statement=problem_statement,
            evidence=evidence_candidate,
            confidence=0.85 if engine_name == "semantic" else 0.75,
            engine=engine_name,
        )
