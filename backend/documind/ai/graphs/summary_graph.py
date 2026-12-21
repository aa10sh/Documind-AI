"""Map-reduce LangGraph workflow for summarizing short or long documents safely."""

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from backend.documind.ai.graphs.state import SummaryGraphState
from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.llm_provider import LLMProvider


def build_summary_graph(
    llm: LLMProvider,
    *,
    max_output_tokens: int = 600,
):
    """Compile a deterministic map-reduce document summarization graph."""

    def map_sections(state: SummaryGraphState) -> dict:
        sections = state.get("sections", [])
        if not sections:
            return {"section_summaries": [], "used_map_reduce": False}
        if len(sections) == 1:
            return {"section_summaries": [sections[0]], "used_map_reduce": False}

        prompt_template = load_prompt("doc_summary_map")
        summaries: list[str] = []
        for section in sections:
            prompt = prompt_template.format(text=section)
            summary = llm.generate(
                [HumanMessage(content=prompt)],
                max_output_tokens=min(250, max_output_tokens),
            ).strip()
            if summary:
                summaries.append(summary)
        return {"section_summaries": summaries, "used_map_reduce": True}

    def reduce_summaries(state: SummaryGraphState) -> dict:
        partials = state.get("section_summaries", [])
        if not partials:
            return {"final_summary": "No readable text available to summarize."}

        prompt_template = load_prompt("doc_summary_reduce")
        joined = "\n\n---\n\n".join(partials)
        prompt = prompt_template.format(summaries=joined)
        final = llm.generate(
            [HumanMessage(content=prompt)],
            max_output_tokens=max_output_tokens,
        ).strip()
        return {"final_summary": final}

    graph = StateGraph(SummaryGraphState)
    graph.add_node("map_sections", map_sections)
    graph.add_node("reduce_summaries", reduce_summaries)
    graph.add_edge(START, "map_sections")
    graph.add_edge("map_sections", "reduce_summaries")
    graph.add_edge("reduce_summaries", END)
    return graph.compile()
