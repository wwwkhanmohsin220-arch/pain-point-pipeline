"""Pain-point detector for the Universal Pain-Point Mining Pipeline.

Evaluates normalized records to determine whether they represent genuine
user problems, frustrations, or workflow frictions vs. noise, announcements, seller ads, or tutorials.
Supports Gemini LLM (Flash) with automatic fallback to a high-precision heuristic rule engine.
"""

from __future__ import annotations

import json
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

from ai.prompts.detection_classifier_prompt import (
    DETECTION_SYSTEM_PROMPT,
    DetectionClassificationOutput,
    format_detection_prompt,
)


@dataclass
class DetectionResult:
    """Standard output representing the pain-point detection outcome."""
    is_pain_point: bool
    confidence: float
    reasoning: str
    detected_signals: List[str] = field(default_factory=list)
    suggested_category: Optional[str] = None
    secondary_category: Optional[str] = None
    is_supplier_listing: bool = False
    engine: str = "heuristic"  # "gemini" or "heuristic"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_pain_point": self.is_pain_point,
            "confidence": round(self.confidence, 3),
            "reasoning": self.reasoning,
            "detected_signals": self.detected_signals,
            "suggested_category": self.suggested_category,
            "secondary_category": self.secondary_category,
            "is_supplier_listing": self.is_supplier_listing,
            "engine": self.engine,
        }


class PainPointDetector:
    """Detects whether an input text represents a genuine pain point."""

    # Heuristic Signal Lexicon
    PAIN_PATTERNS = [
        # Explicit frustration & friction
        r"\b(pain\s*point|frustrat(ed|ing|ion)|annoy(ed|ing|ance)|headache|nightmare|terrible|horrible|dealbreaker)\b",
        r"\b(waste\s*of\s*time|time[\s-]consuming|tedious|painful|struggl(e|ing)|hate\s*(having\s*to|when|that))\b",
        # Inefficiency & manual work
        r"\b(manual(ly)?\s*(process|copy|paste|stitch|entry|workflow)|have\s*to\s*manually)\b",
        r"\b(clutter\s*and\s*confusion|too\s*cumbersome|overhead|bottleneck)\b",
        # Failure & bugs
        r"\b(crashing|freez(es|ing)|broken|fails\s*to|doesn't\s*work|does\s*not\s*work|buggy|regression)\b",
        r"\b(inconsistent|incorrect(ly)?|glitch|defect|misalign(ed|ment)?|renders?\s*(incorrectly|wrong))\b",
        r"\b(workaround|hacky\s*way|duct[\s-]tape\s*solution)\b",
        # Unmet desires & missing features/integrations
        r"\b(wish\s*(there\s*was|it\s*could|there\s*were)|why\s*is\s*there\s*no|is\s*there\s*any\s*tool)\b",
        r"\b(no\s*(built[\s-]in|native|easy)\s*way|missing\s*(feature|integration|support|api))\b",
        r"\b(hard\s*to\s*(use|manage|sync|automate)|cannot\s*(find|do|connect|integrate))\b",
        # Product problem inquiry (e.g. Quora / Reddit: "issues with Slack", "problems with...")
        r"\b(issues?\s*with|problems?\s*with|disadvantages?\s*of|drawbacks?\s*of|downside\s*of)\b",
    ]

    # Supplier / Freelance Gig Seller Patterns (Fiverr / Freelancer seller advertisements)
    SUPPLIER_GIG_PATTERNS = [
        r"\b(i\s*will\s*(fix|debug|create|build|develop|automate|write|scrape))\b",
        r"\b(order\s*now|contact\s*me\s*before\s*order(ing)?|hire\s*me|my\s*gig|seller\s*level)\b",
        r"\b(years\s*of\s*experience\s*in\s*(python|development|programming)|clean\s*code|fast\s*delivery)\b",
        r"\b(custom\s*offer|unlimited\s*revisions|satisfaction\s*guaranteed)\b",
    ]

    # General Noise & Promotional Patterns
    NOISE_PATTERNS = [
        r"\b(show\s*hn:|showcase|built\s*this\s*(over|to|for)|check\s*out\s*(my|our)|introducing\s*(my|our))\b",
        r"\b(release\s*v?\d+\.\d+|changelog|what's\s*new\s*in|announcing\s*the\s*release)\b",
        r"\b(i\s*am\s*a\s*bot|automated\s*message|subreddit\s*rules)\b",
        r"\b(how\s*to\s*(install|configure|setup|use)|beginner\s*question|quick\s*question)\b",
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

        if self.api_key and HAS_GENAI:
            try:
                genai.configure(api_key=self.api_key)
                self._model = genai.GenerativeModel(
                    model_name=self.model_name,
                    system_instruction=DETECTION_SYSTEM_PROMPT,
                    generation_config={
                        "response_mime_type": "application/json",
                        "temperature": 0.1,
                    },
                )
                self.client_available = True
            except Exception as e:
                print(f"[PainPointDetector] Note: Gemini initialization failed ({e}), using heuristic engine.")
                self.client_available = False

    def detect(self, record: Dict[str, Any]) -> DetectionResult:
        """Analyze a record and determine if it represents a genuine pain point."""
        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()

        combined_text = f"{title}\n{text}".strip()

        # Quick reject for ultra-short or empty records
        if len(combined_text) < 25:
            return DetectionResult(
                is_pain_point=False,
                confidence=0.95,
                reasoning="Content is too short or empty to describe a valid pain point.",
                detected_signals=[],
                suggested_category="Noise",
                engine="heuristic",
            )

        # 1. Attempt LLM detection if available
        if self.client_available and self._model:
            try:
                prompt = format_detection_prompt(title=title, text=text, source=source)
                response = self._model.generate_content(prompt)
                parsed = json.loads(response.text)
                
                is_supplier = bool(parsed.get("is_supplier_listing", False))
                is_pain = bool(parsed.get("is_pain_point", False))
                category = parsed.get("category", "Noise")

                # Enforce rule: supplier ads or non-pain are Noise
                if is_supplier or not is_pain:
                    is_pain = False
                    category = "Noise"

                return DetectionResult(
                    is_pain_point=is_pain,
                    confidence=float(parsed.get("confidence", 0.85)),
                    reasoning=str(parsed.get("reasoning", "Evaluated by Gemini Flash.")),
                    detected_signals=list(parsed.get("detected_signals", [])),
                    suggested_category=category,
                    secondary_category=parsed.get("secondary_category"),
                    is_supplier_listing=is_supplier,
                    engine="gemini",
                )
            except Exception as e:
                print(f"[PainPointDetector] Note: Gemini execution encountered error ({e}), falling back to heuristic.")

        # 2. Heuristic rule engine fallback
        return self._detect_heuristic(title=title, text=text, source=source)

    def _detect_heuristic(self, title: str, text: str, source: str) -> DetectionResult:
        """Rule-based heuristic detector combining regex signals and sentiment scoring."""
        content = f"{title}\n{text}".lower()
        signals: List[str] = []

        # 1. Check supplier / freelance seller pitch patterns (Fiverr / Freelancer gigs)
        for pat in self.SUPPLIER_GIG_PATTERNS:
            m = re.search(pat, content, re.IGNORECASE)
            if m:
                return DetectionResult(
                    is_pain_point=False,
                    confidence=0.90,
                    reasoning=f"Identified as freelance gig seller pitch/supplier advertisement: '{m.group(0)}'.",
                    detected_signals=[m.group(0)],
                    suggested_category="Noise",
                    is_supplier_listing=True,
                    engine="heuristic",
                )

        # 2. Check general noise & promotional showcase patterns (e.g. Show HN)
        for pat in self.NOISE_PATTERNS:
            m = re.search(pat, content, re.IGNORECASE)
            if m:
                return DetectionResult(
                    is_pain_point=False,
                    confidence=0.88,
                    reasoning=f"Identified as noise/promotional showcase matching pattern: '{m.group(0)}'.",
                    detected_signals=[m.group(0)],
                    suggested_category="Noise",
                    engine="heuristic",
                )

        # 3. Check pain patterns
        pain_score = 0
        for pat in self.PAIN_PATTERNS:
            matches = list(re.finditer(pat, content, re.IGNORECASE))
            if matches:
                pain_score += len(matches)
                for match in matches[:2]:  # capture up to 2 per pattern
                    matched_str = match.group(0).strip()
                    if matched_str not in signals:
                        signals.append(matched_str)

        # Domain boost: Capterra / G2 review sources inherently contain evaluation signal
        if source in ("capterra", "g2", "appsumo") and pain_score > 0:
            pain_score += 1

        # Github issues with bug / issue / problem keywords
        if source == "github" and any(k in content for k in ("issue", "error", "fail", "unexpected", "reduce clutter")):
            pain_score += 1

        if pain_score >= 1:
            # Confidence increases with number of detected signals
            confidence = min(0.65 + (pain_score * 0.10), 0.95)
            reasoning = f"Detected {len(signals)} pain signal(s) indicating friction or unmet need: {', '.join(signals[:3])}."
            return DetectionResult(
                is_pain_point=True,
                confidence=confidence,
                reasoning=reasoning,
                detected_signals=signals,
                engine="heuristic",
            )

        return DetectionResult(
            is_pain_point=False,
            confidence=0.70,
            reasoning="No significant friction or pain markers detected in the content.",
            detected_signals=[],
            suggested_category="Noise",
            engine="heuristic",
        )

    def detect_batch(self, records: List[Dict[str, Any]]) -> List[DetectionResult]:
        """Detect pain points across a batch of records."""
        return [self.detect(r) for r in records]
