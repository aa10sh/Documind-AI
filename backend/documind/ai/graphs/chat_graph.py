"""Deterministic LangGraph StateGraph builder for DocuMind RAG chat."""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from backend.documind.ai.graphs.chat_nodes import ChatGraphDeps, build_chat_nodes
from backend.documind.ai.graphs.state import ChatGraphState


def build_chat_graph(
    deps: ChatGraphDeps,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Compile the modular RAG chat StateGraph with optional LangGraph checkpointer."""
    nodes = build_chat_nodes(deps)
    graph = StateGraph(ChatGraphState)

    graph.add_node("load_context", nodes["load_context"])
    graph.add_node("detect_language", nodes["detect_language"])
    graph.add_node("translate_query", nodes["translate_query"])
    graph.add_node("rewrite_query", nodes["rewrite_query"])
    graph.add_node("retrieve_documents", nodes["retrieve_documents"])
    graph.add_node("build_context", nodes["build_context"])
    graph.add_node("generate_response", nodes["generate_response"])
    graph.add_node("translate_response", nodes["translate_response"])

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "detect_language")

    graph.add_conditional_edges(
        "detect_language",
        nodes["route_after_detect"],
        {
            "translate_query": "translate_query",
            "rewrite_query": "rewrite_query",
            "retrieve_documents": "retrieve_documents",
        },
    )
    graph.add_conditional_edges(
        "translate_query",
        nodes["route_after_translate_query"],
        {
            "rewrite_query": "rewrite_query",
            "retrieve_documents": "retrieve_documents",
        },
    )
    graph.add_edge("rewrite_query", "retrieve_documents")
    graph.add_edge("retrieve_documents", "build_context")
    graph.add_edge("build_context", "generate_response")
    graph.add_conditional_edges(
        "generate_response",
        nodes["route_after_generate"],
        {
            "translate_response": "translate_response",
            "__end__": END,
        },
    )
    graph.add_edge("translate_response", END)

    return graph.compile(checkpointer=checkpointer)
