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
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model_name = model_name or os.getenv("GEMINI_MODEL", "gemini-flash-latest")
        self.client_available = False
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

        # 2. Try Gemini LLM extraction if client available
        if self.client_available and self._model:
            result = self._extract_gemini(
                title=title,
                text=text,
                category=category,
                source=source,
                detected_signals=detected_signals,
            )
            if result is not None:
                return result

        # 3. Fallback to Heuristic Zero-Key Extraction Engine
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
                "reasoning": "Non-pain record classified as Noise. Scoring bypassed.",
                "engine": extraction.engine,
            }
            return extraction, scoring_dict

        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()
        detected_signals = getattr(detection, "detected_signals", []) if detection else []

        if self.client_available and self._model:
            max_retries = 2
            for attempt in range(max_retries):
                try:
                    # Enforce rate limiter delay (15 RPM compliance)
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

                    extraction = ProblemExtractionResult(
                        problem_statement=parsed.get("problem_statement"),
                        evidence=parsed.get("evidence"),
                        confidence=0.92,
                        engine="gemini",
                        raw_response=parsed,
                    )
                    scoring_dict = {
                        "pain_score": int(parsed.get("pain_score", 50)),
                        "automation_potential": int(parsed.get("automation_potential", 50)),
                        "opportunity_score": int(parsed.get("opportunity_score", 50)),
                        "score_breakdown": parsed.get("score_breakdown", {}),
                        "reasoning": str(parsed.get("reasoning", "Evaluated by Gemini Flash.")),
                        "engine": "gemini",
                    }
                    return extraction, scoring_dict

                except Exception as e:
                    err_str = str(e).lower()
                    if "429" in err_str or "resourceexhausted" in err_str:
                        self._rate_limiter.handle_429_backoff(attempt)
                        continue
                    print(f"[ProblemExtractor] Gemini execution error ({e}), falling back to heuristic.")
                    break

        # Fallback to heuristic
        extraction = self._extract_heuristic(title, text, category, detected_signals)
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
                err_str = str(e).lower()
                if "429" in err_str or "resourceexhausted" in err_str:
                    self._rate_limiter.handle_429_backoff(attempt)
                    continue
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
        """Rule-based heuristic extraction combining sentence ranking and verbatim excerpting."""
        full_content = f"{title}. {text}".strip()
        # Split into individual sentences
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?\n])\s+", full_content)
            if len(s.strip()) > 15
        ]

        if not sentences:
            return ProblemExtractionResult(
                problem_statement=title if title else "Unspecified workflow or software friction.",
                evidence=title if title else "No text provided.",
                confidence=0.60,
                engine="heuristic",
            )

        # 1. Rank sentences based on problem indicator density
        best_sentence = sentences[0]
        max_score = -1

        for sent in sentences:
            score = 0
            # Higher score for sentences matching friction keywords
            for pat in self.PROBLEM_INDICATORS:
                if re.search(pat, sent, re.IGNORECASE):
                    score += 2
            # Higher score for sentences containing Phase 1 detected signals
            for sig in detected_signals:
                if sig.lower() in sent.lower():
                    score += 3
            # Penalize sentences that look like code blocks, URLs, or markdown tables
            if "```" in sent or "http" in sent or "|" in sent:
                score -= 3

            if score > max_score:
                max_score = score
                best_sentence = sent

        # 2. Formulate Problem Statement
        clean_title = re.sub(r"^(issue\s*#?\d+:?\s*|bug:?\s*|feat(ure)?:?\s*)", "", title, flags=re.IGNORECASE).strip()
        if len(clean_title) >= 30 and (max_score <= 0 or clean_title.lower() in best_sentence.lower()):
            problem_statement = f"{clean_title.rstrip('.')}. Users encounter issues during workflow execution."
        else:
            clean_best = best_sentence.rstrip(".")
            if clean_title and clean_title.lower() not in clean_best.lower():
                problem_statement = f"{clean_title}: {clean_best}."
            else:
                problem_statement = f"{clean_best}."

        # Ensure problem statement does not exceed 250 characters
        if len(problem_statement) > 250:
            problem_statement = problem_statement[:247] + "..."

        # 3. Formulate Evidence
        # Evidence must be a verbatim excerpt containing either a detected signal or the best problem sentence
        evidence_candidate = best_sentence
        for sent in sentences:
            for sig in detected_signals:
                if sig.lower() in sent.lower():
                    evidence_candidate = sent
                    break

        # Trim evidence to reasonable quote length (max 220 chars) while maintaining verbatim text
        if len(evidence_candidate) > 220:
            evidence_candidate = evidence_candidate[:217] + "..."

        return ProblemExtractionResult(
            problem_statement=problem_statement,
            evidence=evidence_candidate,
            confidence=0.80,
            engine="heuristic",
        )
