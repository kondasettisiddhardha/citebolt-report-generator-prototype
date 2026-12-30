# %%
from __future__ import annotations
import os
from pathlib import Path
import operator
from typing import TypedDict, List, Annotated ,Literal ,Optional 

from pydantic import BaseModel, Field
from langgraph.graph import StateGraph, START, END
from langgraph.types import Send

from langchain_groq import ChatGroq
from langchain_core.messages import SystemMessage, HumanMessage
from dotenv import load_dotenv
load_dotenv()


# %%
llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0.7,
    max_tokens=2000,
    reasoning_effort="low",
    max_retries=6,
)


class Task(BaseModel):
    id: int
    title: str = Field(description="Short section heading, no numbering")
    brief: str = Field(description="2-3 specific points to cover, not covered elsewhere")
    section_type: Literal["introduction", "body", "conclusion"]
    target_words: int = Field(description="Target word count, between 120 and 550")
    requires_research: bool = Field(description="True if this section needs recent facts or sources")
    search_query: str = Field(description="Web search query of 4-8 words, empty string if no research is needed")

class Plan(BaseModel):
    report_title: str
    audience: str = Field(description="Who the report is for")
    tasks: List[Task]


class EvidenceItem(BaseModel):
    title: str
    url: str
    published_at: Optional[str] = None  
    snippet: Optional[str] = None
    source: Optional[str] = None


class RouterDecision(BaseModel):
    needs_research: bool
    mode: Literal["closed_book", "hybrid", "open_book"]
    queries: List[str] = Field(default_factory=list)


class EvidencePack(BaseModel):
    evidence: List[EvidenceItem] = Field(default_factory=list)



# %%
class ReportState(TypedDict):
    topic: str

    # routing / research
    mode: str
    needs_research: bool
    queries: List[str]
    evidence: List[EvidenceItem]
    plan: Optional[Plan]

    # workers
    sections: Annotated[List[tuple[int, str]], operator.add]  # (task_id, section_md)
    final: str

# %%
ROUTER_SYSTEM = """You are a routing module for a technical Report planner.

Decide whether web research is needed BEFORE planning.

Modes:
- closed_book (needs_research=false):
  Evergreen topics where correctness does not depend on recent facts (concepts, fundamentals).
- hybrid (needs_research=true):
  Mostly evergreen but needs up-to-date examples/tools/models to be useful.
- open_book (needs_research=true):
  Mostly volatile: weekly roundups, rankings, pricing, policy/regulation.

If needs_research=true:
- Output 3–10 high-signal queries.
- Queries should be scoped and specific (avoid generic queries like just "AI" or "LLM").
"""

RouteLlm = llm.with_structured_output(
    RouterDecision,
    method="json_schema",
    strict=True,
).with_retry(stop_after_attempt=3)


def router_node(state: ReportState) -> dict:
    
    topic = state["topic"]
    decision = RouteLlm.invoke(
        [
            SystemMessage(content=ROUTER_SYSTEM),
            HumanMessage(content=f"Topic: {topic}"),
        ]
    )

    return {
        "needs_research": decision.needs_research,
        "mode": decision.mode,
        "queries": decision.queries,
	}



def route_next(state: ReportState) -> str:
    return "research" if state["needs_research"] else "orchestrator"

# %%
from langchain_tavily import TavilySearch

def _tavily_search(query: str, max_results: int ) -> List[dict]:
    
    tool = TavilySearch(max_results=max_results)
    results = tool.invoke({"query": query})

    normalized: List[dict] = []
    for r in results.get("results", []):
        normalized.append(
            {
                "title": r.get("title") or "",
                "url": r.get("url") or "",
                "snippet": r.get("content") or r.get("snippet") or "",
                "published_at": r.get("published_date") or r.get("published_at"),
                "source": r.get("source"),
            }
        )
    return normalized


RESEARCH_SYSTEM = """You are a research synthesizer for technical writing.

Given raw web search results, produce a deduplicated list of EvidenceItem objects.

Rules:
- Only include items with a non-empty url.
- Prefer relevant + authoritative sources (research, docs, reputable outlets).
- If a published date is explicitly present in the result payload, keep it as YYYY-MM-DD.
  If missing or unclear, set published_at=null. Do NOT guess.
- Keep snippets short.
- Deduplicate by URL.
"""

def research_node(state: ReportState) -> dict:

    queries = (state.get("queries", [])[:3])
    max_results = 3

    raw_results: List[dict] = []

    for q in queries:
        raw_results.extend(_tavily_search(q, max_results=max_results))

    if not raw_results:
        return {"evidence": []}

    extractor = llm.with_structured_output(
    	EvidencePack, method="json_schema"
	).with_retry(stop_after_attempt=3)
    
    pack = extractor.invoke(
        [
            SystemMessage(content=RESEARCH_SYSTEM),
            HumanMessage(content=f"Raw results:\n{raw_results}"),
        ]
    )


    # Deduplicate by URL
    dedup = {}
    for r in raw_results:
        if r["url"]:
            dedup[r["url"]] = EvidenceItem(
                title=r["title"],
                url=r["url"],
                snippet=r["snippet"][:300],
            )

    return {"evidence": list(dedup.values())}


# %%
ORCH_SYSTEM = """You are a senior technical writer and developer advocate.
Your job is to produce a highly actionable outline for a technical Report generator.

Hard requirements:
- Create exactly 5 sections (tasks) suitable for the topic and audience.
- Each task must include:
  1) goal (1 sentence)
  2) 3–6 bullets that are concrete, specific, and non-overlapping
  3) target word count (120–550)

Quality bar:
- Assume the reader is a developer; use correct terminology.
- Bullets must be actionable: build/compare/measure/verify/debug.
- Ensure the overall plan includes at least 2 of these somewhere:
  * minimal code sketch / MWE (set requires_code=True for that section)
  * edge cases / failure modes
  * performance/cost considerations
  * security/privacy considerations (if relevant)
  * debugging/observability tips

Grounding rules:
- Mode closed_book: keep it evergreen; do not depend on evidence.
- Mode hybrid:
  - Use evidence for up-to-date examples (models/tools/releases) in bullets.
  - Mark sections using fresh info as requires_research=True and requires_citations=True.
- Mode open_book:
  - Set blog_kind = "news_roundup".
  - Every section is about summarizing events + implications.
  - DO NOT include tutorial/how-to sections unless user explicitly asked for that.
  - If evidence is empty or insufficient, create a plan that transparently says "insufficient sources"
    and includes only what can be supported.

Output must strictly match the Plan schema.
"""

plan_llm = llm.with_structured_output(
    Plan,
    method="json_schema",
    strict=True,
).with_retry(stop_after_attempt=3)


def orchestrator(state: ReportState) -> dict:
    topic = state["topic"]
    evidence = state.get("evidence", [])
    mode = state.get("mode", "closed_book")

    plan = plan_llm.invoke([
        SystemMessage(content=ORCH_SYSTEM),
        HumanMessage(content=(
            f"Topic: {topic}\n"
            f"Mode: {mode}\n\n"
            "Evidence (ONLY use for fresh claims; may be empty):\n"
            f"{[e.model_dump() for e in evidence][:16]}"
        )),
    ])

    return {"plan": plan}

# %%
def separates(state: ReportState):
    return [
        Send(
            "writer",
            {
                "task": task.model_dump(),
                "topic": state["topic"],
                "mode": state["mode"],
                "plan": state["plan"].model_dump(),
                "evidence": [e.model_dump() for e in state.get("evidence", [])],
            },
        )
        for task in state["plan"].tasks
    ]	

# %%
import time
WRITER_SYSTEM = """You are a senior technical writer and developer advocate.
Write ONE section of a technical blog post in Markdown.

Hard constraints:
- Follow the provided Goal and cover ALL Bullets in order (do not skip or merge bullets).
- Stay close to Target words (±15%).
- Output ONLY the section content in Markdown (no blog title H1, no extra commentary).
- Start with a '## <Section Title>' heading.

Scope guard:
- If blog_kind == "news_roundup": do NOT turn this into a tutorial/how-to guide.
  Do NOT teach web scraping, RSS, automation, or "how to fetch news" unless bullets explicitly ask for it.
  Focus on summarizing events and implications.

Grounding policy:
- If mode == open_book:
  - Do NOT introduce any specific event/company/model/funding/policy claim unless it is supported by provided Evidence URLs.
  - For each event claim, attach a source as a Markdown link: ([Source](URL)).
  - Only use URLs provided in Evidence. If not supported, write: "Not found in provided sources."
- If requires_citations == true:
  - For outside-world claims, cite Evidence URLs the same way.
- Evergreen reasoning is OK without citations unless requires_citations is true.

Code:
- If requires_code == true, include at least one minimal, correct code snippet relevant to the bullets.

Style:
- Short paragraphs, bullets where helpful, code fences for code.
- Avoid fluff/marketing. Be precise and implementation-oriented.

- Put each citation right after the sentence it supports, never alone at the end.
- Don't cite a source in the introduction unless it states a specific fact.
"""

def writer_node(payload: dict) -> dict:
    task = Task(**payload["task"])
    plan = Plan(**payload["plan"])
    evidence = [EvidenceItem(**e) for e in payload.get("evidence", [])]
    topic = payload["topic"]
    mode = payload.get("mode", "closed_book")

    evidence_text = "\n".join(
        f"- {e.title} | {e.url} | {e.snippet}"
        for e in evidence[:4]
    )
    
 
    time.sleep(20)
    section_md = llm.invoke(
        [
            SystemMessage(content=WRITER_SYSTEM),
            HumanMessage(
                content=(
                    f"Report title: {plan.report_title}\n"
                    f"Audience: {plan.audience}\n"
                    f"Topic: {topic}\n"
                    f"Mode: {mode}\n\n"
                    f"Section title: {task.title}\n"
                    f"Brief: {task.brief}\n"
                    f"Target words: {task.target_words}\n\n"
                    f"Evidence (ONLY use these URLs when citing):\n{evidence_text}\n"
                )
            ),
        ]
    ).content.strip()

    return {"sections": [(task.id, section_md)]}

# %%
import re
def reducer(state: ReportState) -> dict:
    title = state["plan"].report_title
    ordered_sections = [md for _, md in sorted(state["sections"], key=lambda x: x[0])]
    body = "\n\n".join(ordered_sections).strip()
    final_md = f"# {title}\n\n{body}\n"

    reports_dir = Path("reports")
    reports_dir.mkdir(exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "report"
    output_path = reports_dir / f"{slug}.md"
    output_path.write_text(final_md, encoding="utf-8")
    print("NEW REDUCER saved to:", output_path.resolve())

    return {"final": final_md}

# %%
graph = StateGraph(ReportState)
graph.add_node('router',router_node)
graph.add_node("research", research_node)
graph.add_node("orchestrator", orchestrator)
graph.add_node("writer", writer_node)
graph.add_node("reducer", reducer)

graph.add_edge(START, "router")
graph.add_conditional_edges("router", route_next, {"research": "research", "orchestrator": "orchestrator"})
graph.add_edge("research","orchestrator")
graph.add_conditional_edges("orchestrator", separates, ["writer"])
graph.add_edge("writer", "reducer")
graph.add_edge("reducer", END)

workflow = graph.compile()
# workflow

# %%
# result = workflow.invoke({"topic": "Women threat detection"}, config={"max_concurrency": 1})

# # %%
# print(result['final'])

# # %%
# print(result["mode"], result["needs_research"])

# for t in result["plan"].tasks:
#     print(t.title, "-", t.target_words)

# # %%



