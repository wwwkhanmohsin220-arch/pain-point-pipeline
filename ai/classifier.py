"""Opportunity Classifier for the Universal Pain-Point Mining Pipeline.

Classifies detected pain points into the 7 canonical roadmap categories:
1. Bug
2. Feature Request
3. Automation Need
4. Manual Workflow
5. Missing Integration
6. Software Gap
7. Noise

Supports Gemini LLM with an automatic, high-precision domain heuristic fallback.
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

from ai.pain_point_detector import DetectionResult
from ai.prompts.detection_classifier_prompt import (
    CANONICAL_CATEGORIES,
    DETECTION_SYSTEM_PROMPT,
    format_detection_prompt,
)


@dataclass
class ClassificationResult:
    """Standard output representing the opportunity classification outcome."""
    category: str
    confidence: float
    reasoning: str
    secondary_category: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    engine: str = "heuristic"  # "gemini" or "heuristic"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category,
            "confidence": round(self.confidence, 3),
            "reasoning": self.reasoning,
            "secondary_category": self.secondary_category,
            "tags": self.tags,
            "engine": self.engine,
        }


class OpportunityClassifier:
    """Classifies pain points into canonical opportunity categories."""

    CATEGORIES = CANONICAL_CATEGORIES

    # Category pattern lexicons for heuristic classification
    CATEGORY_PATTERNS = {
        "Bug": [
            r"\b(bug|defect|crash|crashes|crashing|freeze|freezes|error|exception|fails?|broken|regression|stack\s*trace)\b",
            r"\b(null\s*pointer|segfault|unexpected\s*behavior|malfunction)\b",
        ],
        "Automation Need": [
            r"\b(automat(e|ed|ion|ing)|script(ing)?|bot|agent|trigger|scheduled?|cron|workflow\s*builder)\b",
            r"\b(auto[\s-]detect|auto[\s-]create|auto[\s-]sync|auto[\s-]generate)\b",
        ],
        "Manual Workflow": [
            r"\b(manual(ly)?|by\s*hand|copy[\s-]paste|copying\s*and\s*pasting|repetitive|tedious)\b",
            r"\b(excel|spreadsheet|csv\s*stitching|data\s*entry|human\s*bottleneck)\b",
        ],
        "Missing Integration": [
            r"\b(integrat(e|ion|ions)|webhook|api\s*support|connect(or|ing)?|sync(ing)?)\b",
            r"\b(talk\s*to\s*each\s*other|export\s*to\s*(slack|notion|jira|hubspot|zapier))\b",
        ],
        "Software Gap": [
            r"\b(no\s*(tool|software|app|solution|platform)\s*(exists|available)|looking\s*for\s*(a\s*tool|an\s*app))\b",
            r"\b(is\s*there\s*any\s*(tool|software)|alternative\s*to|market\s*gap)\b",
        ],
        "Feature Request": [
            r"\b(feature\s*request|enhancement|would\s*be\s*(great|nice|helpful)\s*if|wish\s*(it|there)\s*(could|had))\b",
            r"\b(please\s*add|allow\s*us\s*to|option\s*to|support\s*for|new\s*capability)\b",
        ],
    }

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = "gemini-1.5-flash",
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model_name = model_name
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
                print(f"[OpportunityClassifier] Note: Gemini initialization failed ({e}), using heuristic engine.")
                self.client_available = False

    def classify(
        self,
        record: Dict[str, Any],
        detection: Optional[DetectionResult] = None,
    ) -> ClassificationResult:
        """Classify a record into one of the 7 canonical categories."""
        title = (record.get("title") or "").strip()
        text = (record.get("normalized_text") or record.get("text") or "").strip()
        source = (record.get("source") or "").strip()

        # If detection was explicitly provided and flagged as NOT a pain point, classify as Noise
        if detection and not detection.is_pain_point:
            return ClassificationResult(
                category="Noise",
                confidence=detection.confidence,
                reasoning=f"Classified as Noise because detector marked content as non-pain point: {detection.reasoning}",
                tags=[],
                engine=detection.engine,
            )

        # 1. Attempt LLM classification if client is active
        if self.client_available and self._model:
            try:
                prompt = format_detection_prompt(title=title, text=text, source=source)
                response = self._model.generate_content(prompt)
                parsed = json.loads(response.text)

                category = parsed.get("category", "Feature Request")
                if category not in self.CATEGORIES:
                    category = "Feature Request"

                return ClassificationResult(
                    category=category,
                    confidence=float(parsed.get("confidence", 0.8)),
                    reasoning=str(parsed.get("reasoning", "Classified via Gemini Flash.")),
                    tags=list(parsed.get("detected_signals", [])),
                    engine="gemini",
                )
            except Exception:
                pass

        # 2. Heuristic fallback
        return self._classify_heuristic(title=title, text=text, source=source, detection=detection)

    def _classify_heuristic(
        self,
        title: str,
        text: str,
        source: str,
        detection: Optional[DetectionResult] = None,
    ) -> ClassificationResult:
        """Rule-based heuristic classifier weighting pattern occurrences."""
        content = f"{title}\n{text}".lower()

        scores: Dict[str, int] = {cat: 0 for cat in self.CATEGORY_PATTERNS}
        matched_terms: Dict[str, List[str]] = {cat: [] for cat in self.CATEGORY_PATTERNS}

        for cat, patterns in self.CATEGORY_PATTERNS.items():
            for pat in patterns:
                matches = list(re.finditer(pat, content, re.IGNORECASE))
                if matches:
                    scores[cat] += len(matches) * 2
                    for m in matches[:2]:
                        matched_terms[cat].append(m.group(0))

        # Title keyword bonus (higher intent in title)
        title_lower = title.lower()
        for cat, patterns in self.CATEGORY_PATTERNS.items():
            for pat in patterns:
                if re.search(pat, title_lower, re.IGNORECASE):
                    scores[cat] += 3

        # Contextual boosts
        if source == "github":
            # GitHub issues frequently skew towards Bug or Feature Request
            if any(k in content for k in ("fix", "crash", "error", "exception")):
                scores["Bug"] += 2
            elif any(k in content for k in ("add", "allow", "support", "enhancement")):
                scores["Feature Request"] += 2

        # Sort categories by score
        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        top_category, top_score = ranked[0]
        second_category, second_score = ranked[1] if len(ranked) > 1 else (None, 0)

        if top_score > 0:
            confidence = min(0.65 + (top_score * 0.05), 0.95)
            tags = matched_terms.get(top_category, [])
            reasoning = f"Matched {top_category} pattern signals: {', '.join(tags[:3])}."
            return ClassificationResult(
                category=top_category,
                confidence=confidence,
                reasoning=reasoning,
                secondary_category=second_category if second_score > 0 else None,
                tags=tags,
                engine="heuristic",
            )

        # Default fallback for pain points with general friction: Feature Request
        default_cat = "Feature Request" if (detection and detection.is_pain_point) else "Noise"
        return ClassificationResult(
            category=default_cat,
            confidence=0.60,
            reasoning=f"No specialized category patterns matched; defaulted to {default_cat}.",
            secondary_category=None,
            tags=[],
            engine="heuristic",
        )

    def classify_batch(
        self,
        records: List[Dict[str, Any]],
        detections: Optional[List[DetectionResult]] = None,
    ) -> List[ClassificationResult]:
        """Classify a batch of records."""
        results = []
        for i, record in enumerate(records):
            det = detections[i] if (detections and i < len(detections)) else None
            results.append(self.classify(record, detection=det))
        return results
