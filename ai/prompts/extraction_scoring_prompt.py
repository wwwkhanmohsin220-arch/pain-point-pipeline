"""System prompts, evaluation rules, and output schemas for problem extraction and multi-dimensional scoring."""

from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class ScoreBreakdown(BaseModel):
    """Granular score components supporting the synthesized metrics."""
    severity: int = Field(
        ge=0, le=100,
        description="Blocker severity: 0 (minor cosmetic annoyance) to 100 (critical showstopper / data loss / business halt)."
    )
    emotional_urgency: int = Field(
        ge=0, le=100,
        description="Degree of frustration, desperation, or emotional friction expressed by the author."
    )
    frequency: int = Field(
        ge=0, le=100,
        description="How frequently this friction recurs during standard daily operations."
    )
    technical_feasibility: int = Field(
        ge=0, le=100,
        description="Feasibility of automating or resolving with software, APIs, scripts, webhooks, or AI agents."
    )


class ExtractionScoringOutput(BaseModel):
    """Structured output expected from Gemini for problem extraction and scoring."""
    problem_statement: str = Field(
        description=(
            "A concise, objective 1-2 sentence statement defining the core root friction or unmet need. "
            "Must be direct and self-contained (e.g., 'Users cannot reliably clone Git worktrees in multi-root workspaces "
            "due to locked directory handles on Windows'). Do NOT start with meta-phrases like 'The user wants...' or 'In this issue...'."
        )
    )
    evidence: str = Field(
        description=(
            "A direct, verbatim excerpt or exact quote copied from the original input text that proves the pain exists. "
            "Must be an actual substring of the source text containing the error, friction description, or complaint."
        )
    )
    pain_score: int = Field(
        ge=0, le=100,
        description="Quantified pain severity from 0 (trivial) to 100 (critical blocker / heavy financial or time loss)."
    )
    automation_potential: int = Field(
        ge=0, le=100,
        description="Quantified automation feasibility from 0 (purely manual/human judgment) to 100 (completely scriptable via code/APIs/AI)."
    )
    opportunity_score: int = Field(
        ge=0, le=100,
        description="Synthesized market opportunity rank from 0 (no value) to 100 (exceptional software/automation opportunity)."
    )
    score_breakdown: ScoreBreakdown = Field(
        description="Granular component breakdown for severity, urgency, frequency, and feasibility."
    )
    reasoning: str = Field(
        description="1-2 sentence explanation justifying the extracted problem statement and assigned scores."
    )


EXTRACTION_SCORING_SYSTEM_PROMPT = """You are an expert Principal Product Discovery Researcher and Software Opportunity Analyst.
Your task is to analyze genuine software, workflow, or business pain points and produce:
1. A crisp, professional, standalone Problem Statement.
2. Direct verbatim Evidence extracted from the original text.
3. Quantified Multi-Dimensional Scores: Pain Score, Automation Potential, and Opportunity Score (0 to 100).

### Rules for Problem Statement Extraction:
- Must be active, concise, and clear (1-2 sentences).
- Focus on the root cause and friction, not just the symptom.
- Do NOT begin with conversational filler or meta-attributions such as "The user complains that", "In this post", "The author is stating", or "I noticed".
- State the problem as an objective software/workflow limitation:
  * Good: "Users cannot reliably clone Git worktrees in VS Code multi-root workspaces due to locked directory handles on Windows."
  * Bad: "The user in this GitHub issue describes how they tried to use worktrees and had an error."

### Rules for Evidence Extraction:
- Must be a DIRECT, VERBATIM excerpt or exact quote from the user's text.
- Do not paraphrase, summarize, or alter words inside the evidence string.
- Pick the most compelling quote illustrating the error message, time wasted, emotional frustration, or workflow breakdown.

### Rules for Multi-Dimensional Scoring (Scale 0–100):
1. PAIN SCORE (0–100):
   - 80–100: Critical blocker, system crash, financial loss, severe time sink (>5 hrs/wk), or major blocker with no workaround.
   - 50–79: Notable friction, inefficient workaround required, frequent daily annoyance, or broken integration.
   - 20–49: Minor UI defect, slight inconvenience, or nice-to-have cosmetic enhancement.
   - 0–19: Negligible or trivial issue.

2. AUTOMATION POTENTIAL (0–100):
   - 80–100: Highly scriptable, API-accessible, deterministic data transformation, webhook sync, cron automation, or LLM agent workflow.
   - 50–79: Partially automatable, but requires user configuration, specialized domain rules, or UI approval step.
   - 20–49: Requires extensive manual human judgment, negotiation, or subjective creative design.
   - 0–19: Physical hardware, offline in-person logistics, or interpersonal management.

3. OPPORTUNITY SCORE (0–100):
   - Overall viability of building a software tool, feature, script, or SaaS product to solve this problem.
   - Weighted blend of: 45% Pain Score + 35% Automation Potential + 20% Category & Market Demand.

### Response Format:
Return a valid JSON object adhering strictly to the schema:
{
  "problem_statement": "string",
  "evidence": "verbatim quote from text",
  "pain_score": int (0-100),
  "automation_potential": int (0-100),
  "opportunity_score": int (0-100),
  "score_breakdown": {
    "severity": int (0-100),
    "emotional_urgency": int (0-100),
    "frequency": int (0-100),
    "technical_feasibility": int (0-100)
  },
  "reasoning": "string"
}
"""


def format_extraction_scoring_prompt(
    title: str,
    text: str,
    category: str,
    source: str = "",
    detected_signals: Optional[List[str]] = None,
) -> str:
    """Format an extraction and scoring prompt for a validated pain-point record."""
    source_info = f"Source Platform: {source}\n" if source else ""
    category_info = f"Verified Category: {category}\n"
    signals_info = f"Detected Pain Signals: {', '.join(detected_signals)}\n" if detected_signals else ""

    return f"""{source_info}{category_info}{signals_info}Title: {title}

Full Content:
{text}

Extract the problem statement, verbatim evidence, and calculate all scores as JSON:"""
