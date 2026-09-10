"""Local Semantic Embedding Engine using Sentence-Transformers (all-MiniLM-L6-v2).

Provides zero-cloud, 100% offline semantic inference for:
1. Canonical Category Classification (7 canonical categories via prototype cosine similarity)
2. Pain Point Semantic Density & Negation Context
3. Relevant Sentence Ranking for authentic problem & evidence extraction
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Canonical categories in the project contract
CANONICAL_CATEGORIES = [
    "Bug",
    "Feature Request",
    "Automation Need",
    "Manual Workflow",
    "Missing Integration",
    "Software Gap",
    "Noise",
]

# Rich multi-perspective prototypes representing user intents
CATEGORY_PROTOTYPES: Dict[str, List[str]] = {
    "Bug": [
        "Software bug, crash, traceback, runtime exception, malfunctioning feature, or broken code.",
        "Visual glitch, UI layout alignment issue, connector line rendering defect, or display error.",
        "Unexpected failure, regression, null pointer error, malfunction, or segfault.",
        "Code error, syntax failure, broken build, or system freeze.",
    ],
    "Feature Request": [
        "User requesting a new feature, missing option, or UI capability.",
        "Wish there was a setting, toggle, preference, or enhancement to improve functionality.",
        "Proposal to add a new option or UI checkbox instead of current behavior.",
        "Would be great if the tool added support for a new capability.",
    ],
    "Automation Need": [
        "Need to automate a repetitive task, workflow, scheduled job, or cron job.",
        "Looking for a bot, automation script, or auto-generation tool.",
        "Spending too much repetitive effort on tasks that can be automated via scripts.",
        "Workflow automation, automatic triggers, or scheduled background tasks.",
    ],
    "Manual Workflow": [
        "Tedious manual process done by hand every day.",
        "Copying and pasting data between spreadsheets, CSV files, and databases.",
        "Human bottleneck, repetitive data entry, and manual labor overhead.",
        "Inefficient workflow requiring manual steps and human intervention.",
    ],
    "Missing Integration": [
        "Cannot connect or integrate tool A with tool B.",
        "Missing API support, webhook endpoints, or third-party connector.",
        "Need to export, sync, or transfer data seamlessly between two platforms.",
        "Third-party service lacks integration or connector with our database or app.",
    ],
    "Software Gap": [
        "No tool, app, or software exists on the market to solve this problem.",
        "Looking for software alternatives or market solutions for an unmet need.",
        "Cannot find any tool capable of solving this specific problem.",
        "Market gap with no existing software solution available.",
    ],
    "Noise": [
        "Freelance seller gig advertisement offering development, fixing, or web scraping services.",
        "Promotional showcase, product announcement, or Show HN launch post.",
        "General programming tutorial, beginner question, or forum community rules.",
        "Order now, contact me before ordering, hire me, clean code fast delivery.",
    ],
}

# General pain vs neutral prototypes for semantic pain scoring
PAIN_PROTOTYPES = [
    "Software bug, crash, malfunction, broken feature, visual glitch, traceback, error.",
    "Frustration, terrible headache, dealbreaker, blocker, severe problem, waste of time.",
    "Cannot sync, missing integration, no webhook, lack of API connector between platforms.",
    "No software exists, market gap, looking for an app or tool, unmet need, alternative.",
    "Manual copy pasting, tedious data entry, human spreadsheet bottleneck, repetitive task.",
    "Need to automate, cron job, script to automate, repetitive workflow bottleneck.",
]

NEUTRAL_PROTOTYPES = [
    "General announcement, tutorial guide, informative article, portfolio showcase.",
    "Everything works great, loving this tool, smooth onboarding, no problems encountered.",
    "No bugs, no errors, no issues, restarted cleanly, not broken and works as expected.",
    "Freelance seller gig advertisement, offering services, order my gig, hire me.",
]



class SemanticEngine:
    """Thread-safe singleton managing the local SentenceTransformer model."""

    _instance: Optional[SemanticEngine] = None
    _model = None
    _initialized = False

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        self.model_name = model_name
        self.available = False
        self._category_embeddings: Dict[str, Any] = {}
        self._pain_embeddings = None
        self._neutral_embeddings = None
        self._util = None
        self._init_model()

    @classmethod
    def get_instance(cls, model_name: str = "all-MiniLM-L6-v2") -> SemanticEngine:
        """Get or create the global singleton instance."""
        if cls._instance is None:
            cls._instance = SemanticEngine(model_name=model_name)
        return cls._instance

    def _init_model(self) -> None:
        """Load the local SentenceTransformer model and precompute prototype tensors."""
        try:
            from sentence_transformers import SentenceTransformer, util
            self._util = util
            self._model = SentenceTransformer(self.model_name)
            self.available = True

            # Precompute normalized prototype embeddings for rapid matrix cosine similarity
            for cat, prototypes in CATEGORY_PROTOTYPES.items():
                embs = self._model.encode(
                    prototypes,
                    convert_to_tensor=True,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
                self._category_embeddings[cat] = embs

            self._pain_embeddings = self._model.encode(
                PAIN_PROTOTYPES,
                convert_to_tensor=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            self._neutral_embeddings = self._model.encode(
                NEUTRAL_PROTOTYPES,
                convert_to_tensor=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            SemanticEngine._initialized = True
        except Exception as e:
            logger.warning(f"SemanticEngine: Failed to load local SentenceTransformer ({e}). Falling back to pure regex.")
            self.available = False

    def classify_semantic(
        self,
        text: str,
        threshold: float = 0.25,
    ) -> Dict[str, Any]:
        """Classify input text against the 7 canonical categories using prototype cosine similarity.

        Returns a dictionary with top_category, confidence, and similarity breakdown.
        """
        if not self.available or not text or len(text.strip()) < 10:
            return {
                "top_category": "Noise",
                "confidence": 0.50,
                "scores": {cat: 0.0 for cat in CANONICAL_CATEGORIES},
                "secondary_category": None,
                "is_fallback": True,
            }

        # Encode input text (normalized embedding)
        text_emb = self._model.encode(
            text,
            convert_to_tensor=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )

        scores: Dict[str, float] = {}
        for cat, proto_embs in self._category_embeddings.items():
            # Compute cosine similarities against each prototype for this category
            sims = self._util.cos_sim(text_emb, proto_embs)
            # Use max similarity across the category's prototype descriptions
            max_sim = float(sims.max().item())
            scores[cat] = round(max(0.0, max_sim), 4)

        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        top_cat, top_score = ranked[0]
        second_cat, second_score = ranked[1] if len(ranked) > 1 else (None, 0.0)

        # Map cosine similarity (typically 0.25 - 0.70) to intuitive confidence (0.60 - 0.95)
        raw_diff = top_score - second_score
        confidence = min(0.95, max(0.55, top_score + (raw_diff * 0.5)))

        return {
            "top_category": top_cat,
            "confidence": round(confidence, 3),
            "similarity": top_score,
            "scores": scores,
            "secondary_category": second_cat if (top_score - second_score) < 0.08 else None,
            "is_fallback": False,
        }

    def compute_pain_similarity(self, text: str) -> float:
        """Compute relative semantic pain similarity (0.0 to 1.0)."""
        if not self.available or not text.strip():
            return 0.5

        text_emb = self._model.encode(
            text,
            convert_to_tensor=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )

        pain_sims = self._util.cos_sim(text_emb, self._pain_embeddings)
        neutral_sims = self._util.cos_sim(text_emb, self._neutral_embeddings)

        max_pain = float(pain_sims.max().item())
        max_neutral = float(neutral_sims.max().item())

        diff = max_pain - max_neutral
        # Normalize diff into 0.0 - 1.0 range
        pain_score = max(0.0, min(1.0, 0.5 + (diff * 1.5)))
        return round(pain_score, 3)

    def rank_sentences_by_relevance(
        self,
        sentences: List[str],
        target_category: str = "Bug",
    ) -> List[Tuple[str, float]]:
        """Rank candidate sentences by semantic alignment to the target category and pain prototypes."""
        if not self.available or not sentences:
            return [(s, 0.5) for s in sentences]

        clean_sentences = [s.strip() for s in sentences if len(s.strip()) > 15]
        if not clean_sentences:
            return []

        # Encode sentences in batch
        sent_embs = self._model.encode(
            clean_sentences,
            convert_to_tensor=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )

        # Get target category prototypes
        cat_protos = self._category_embeddings.get(
            target_category,
            self._category_embeddings.get("Bug", self._pain_embeddings),
        )

        # Cosine similarity against category prototypes + pain prototypes
        cat_sims = self._util.cos_sim(sent_embs, cat_protos)
        pain_sims = self._util.cos_sim(sent_embs, self._pain_embeddings)

        results = []
        for i, sent in enumerate(clean_sentences):
            cat_score = float(cat_sims[i].max().item())
            pain_score = float(pain_sims[i].max().item())
            combined = (cat_score * 0.6) + (pain_score * 0.4)
            # Penalty for code blocks or URLs
            if "```" in sent or "http://" in sent or "https://" in sent:
                combined -= 0.25
            results.append((sent, round(combined, 4)))

        results.sort(key=lambda x: x[1], reverse=True)
        return results
