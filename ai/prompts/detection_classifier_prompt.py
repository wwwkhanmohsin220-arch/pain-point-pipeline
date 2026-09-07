"""System prompts, evaluation rules, and output schemas for detection and classification."""

from typing import List, Literal, Optional
from pydantic import BaseModel, Field

CANONICAL_CATEGORIES = [
    "Bug",
    "Feature Request",
    "Automation Need",
    "Manual Workflow",
    "Missing Integration",
    "Software Gap",
    "Noise",
]

CategoryLiteral = Literal[
    "Bug",
    "Feature Request",
    "Automation Need",
    "Manual Workflow",
    "Missing Integration",
    "Software Gap",
    "Noise",
]


class DetectionClassificationOutput(BaseModel):
    """Structured output expected from LLM for a single record."""
    is_pain_point: bool = Field(
        description="True if the text contains a genuine software/workflow problem, blocker, inefficiency, or friction from a user/buyer perspective. False if neutral, seller ad, showcase, or noise."
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0."
    )
    category: CategoryLiteral = Field(
        description="The primary category. Must be one of: Bug, Feature Request, Automation Need, Manual Workflow, Missing Integration, Software Gap, Noise. (Must be Noise if is_pain_point is False)."
    )
    secondary_category: Optional[str] = Field(
        default=None,
        description="Optional secondary category if applicable."
    )
    detected_signals: List[str] = Field(
        default_factory=list,
        description="Specific keywords, phrases, or emotional friction cues detected in the text."
    )
    reasoning: str = Field(
        description="Brief 1-2 sentence explanation justifying the detection and category assignment."
    )
    is_supplier_listing: bool = Field(
        default=False,
        description="True if the author is selling a service, advertising a freelance gig, or promoting a product, rather than experiencing a pain point."
    )


DETECTION_SYSTEM_PROMPT = """You are an expert Product Discovery Researcher and Opportunity Analyst.
Your task is to analyze scraped community posts, software reviews, freelance job descriptions, and developer issues to detect genuine software, workflow, or automation pain points.

### Critical Evaluation Guidelines:

1. BUYER PAIN POINT vs SELLER / PROMOTIONAL AD:
   - Genuine Pain Point (is_pain_point = True):
     * A user, buyer, client, or developer experiencing friction, bugs, manual toil, or missing functionality.
     * Examples: "How do I automate this repetitive manual export?", "VS Code crashes when opening large diffs", "Looking to hire someone to fix broken Python script".
   - Seller Ad / Supplier Listing (is_pain_point = False, category = "Noise"):
     * Freelance gig offers, freelancer self-promotions, or seller ads (e.g. Fiverr "I will fix python errors and debug your script", "Hire me for web scraping").
     * These represent supplier services, NOT organic buyer pain points. Mark is_pain_point=False, is_supplier_listing=True, category="Noise".
   - Product Showcase / Self-Promotion (is_pain_point = False, category = "Noise"):
     * Posts titled "Show HN:", product launches, weekend projects, or marketing announcements ("Check out my new tool", "Announcing release v2.0"). Mark is_pain_point=False, category="Noise".

2. STRICT CATEGORY DEFINITIONS (pick EXACTLY one):
   - "Bug": Software defect, crash, error, unexpected behavior, UI/visual layout defect (e.g. line layout connectors misaligned), or regression in existing functionality.
   - "Feature Request": Desired new capability, UX enhancement, configuration option, or UI refinement in an existing tool/workflow (e.g. VS Code worktree via agent vs checkbox to reduce UI clutter).
   - "Automation Need": Repetitive, manual process that requires scripting, bots, cron scheduling, or workflow automation. (Do NOT assign just because the text mentions 'script' or 'agent'; requires actual automation intent).
   - "Manual Workflow": Tedious data entry, copy-pasting, CSV stitching, human bottleneck in day-to-day operations.
   - "Missing Integration": Two tools or services failing to communicate, missing webhooks, API synchronization needs. (Do NOT assign for visual connectors or line drawings).
   - "Software Gap": A completely missing standalone tool or solution where no good existing software exists on the market.
   - "Noise": Trivial banter, non-problem, tutorial, release announcement, showcase, or seller gig ad. (MUST be "Noise" if is_pain_point is False).

### Response Rules:
Return a JSON object adhering strictly to the schema:
{
  "is_pain_point": true | false,
  "confidence": float (0.0 to 1.0),
  "category": "Bug" | "Feature Request" | "Automation Need" | "Manual Workflow" | "Missing Integration" | "Software Gap" | "Noise",
  "secondary_category": string | null,
  "detected_signals": ["quote/phrase 1", "quote/phrase 2"],
  "reasoning": "string",
  "is_supplier_listing": true | false
}
"""


def format_detection_prompt(title: str, text: str, source: str = "") -> str:
    """Format an analysis prompt for a single record."""
    source_info = f"Source Platform: {source}\n" if source else ""
    return f"""{source_info}Title: {title}

Content:
{text}

Analyze the above content and return the JSON evaluation:"""
