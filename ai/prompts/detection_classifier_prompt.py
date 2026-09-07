"""System prompts, evaluation rules, and output schemas for detection and classification."""

from typing import List, Literal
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
        description="True if the text contains a genuine software/workflow problem, blocker, inefficiency, or friction. False if neutral, spam, question, or noise."
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0."
    )
    category: CategoryLiteral = Field(
        description="The primary category. Must be one of: Bug, Feature Request, Automation Need, Manual Workflow, Missing Integration, Software Gap, Noise."
    )
    detected_signals: List[str] = Field(
        default_factory=list,
        description="Specific keywords, phrases, or emotional friction cues detected in the text."
    )
    reasoning: str = Field(
        description="Brief 1-2 sentence explanation justifying the detection and category assignment."
    )


DETECTION_SYSTEM_PROMPT = """You are an expert Product Discovery Researcher and Opportunity Analyst.
Your task is to analyze scraped community posts, software reviews, freelance job descriptions, and developer issues to detect genuine software, workflow, or automation pain points.

### Evaluation Guidelines:

1. IS PAIN POINT (is_pain_point = True):
   - Explicit frustration, friction, blocker, or wasted time.
   - A manual repetitive task that could be automated.
   - A broken workflow, confusing UX, or software limitation.
   - Missing integrations between tools, missing APIs, or custom glue-code struggles.
   - Genuine software bugs causing workflow interruption.

2. IS NOISE (is_pain_point = False):
   - Product announcements, release notes, or changelogs.
   - Beginner "how-to" questions without tool defects (e.g. "How do I print in Python?").
   - Pure positive praise, compliments, or marketing promotions.
   - Off-topic, spam, non-software/non-automation complaints (e.g. general life complaints).

### Strict Category Definitions (pick EXACTLY one):
- "Bug": Software defect, crash, unexpected behavior, regression, or error breaking intended functionality.
- "Feature Request": Desired new capability or enhancement in an existing tool or framework.
- "Automation Need": Repetitive, manual, multi-step process that should be automated by scripts, bots, or AI.
- "Manual Workflow": Tedious data entry, copy-pasting, CSV stitching, or human bottleneck in day-to-day operations.
- "Missing Integration": Two tools/services that fail to talk to each other, missing webhooks/APIs, sync issues.
- "Software Gap": A completely missing standalone tool or solution where no good existing software exists on the market.
- "Noise": Trivial banter, non-problem, tutorial, release announcement, or irrelevance. (Must be "Noise" if is_pain_point is False).

### Response Rules:
Return a JSON object adhering strictly to the required schema:
{
  "is_pain_point": true | false,
  "confidence": float (0.0 to 1.0),
  "category": "Bug" | "Feature Request" | "Automation Need" | "Manual Workflow" | "Missing Integration" | "Software Gap" | "Noise",
  "detected_signals": ["quote/phrase 1", "quote/phrase 2"],
  "reasoning": "string"
}
"""


def format_detection_prompt(title: str, text: str, source: str = "") -> str:
    """Format an analysis prompt for a single record."""
    source_info = f"Source: {source}\n" if source else ""
    return f"""{source_info}Title: {title}

Content:
{text}

Analyze the above content and return the JSON evaluation:"""
