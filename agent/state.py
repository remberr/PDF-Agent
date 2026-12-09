from typing import Any, Dict, List, Literal, TypedDict


SpecialistStep = Literal['qa', 'source', 'summary', 'keyword', 'compare']


class CollaborationNotes(TypedDict):
    # Agent name
    agent: str

    # Execution status
    status: str

    # Coordinated intermediate answer
    answer: str

    # Contradictions, weak claims, or quality issues
    issues: List[str]

    # Information needed to improve the final answer
    missing_information: List[str]

    # Suggestions for the reviewer or future workflow
    recommendations: List[str]

    # Whether another specialist step should be executed
    needs_revision: bool

    # Specialist steps requested for lightweight revision
    next_steps: List[SpecialistStep]


def empty_collaboration_notes() -> CollaborationNotes:
    """
    Build the default Collaboration Agent state.
    """

    return {
        "agent": "Collaboration Agent",
        "status": "skipped",
        "answer": "",
        "issues": [],
        "missing_information": [],
        "recommendations": [],
        "needs_revision": False,
        "next_steps": []
    }


class AgentState(TypedDict):
    # User question
    question: str

    # Planned agent steps
    steps: List[SpecialistStep]

    # Current executing step
    current_step: str

    # Specialist steps completed in the current workflow
    completed_steps: List[SpecialistStep]

    # Output from specific agents
    answers: List[str]

    # Final answer from Reviewer Agent
    answer: str

    # Retrieved source documents
    results: List[Any]

    # Collaboration analysis before final review
    collaboration_notes: CollaborationNotes

    # Number of lightweight revision attempts
    revision_count: int

    # Per-node and per-specialist execution time in milliseconds
    timings: Dict[str, float]

    # Explicit node outcomes, including fallback and failed specialist steps.
    node_statuses: Dict[str, dict]

    # Session-scoped vector retrieval interface
    vectorstore: Any

    # Uploaded PDF filenames in the current session
    loaded_pdfs: List[str]

    # Chat history
    chat_history: list


def create_initial_agent_state(
    question,
    vectorstore,
    chat_history,
    loaded_pdfs=None
) -> AgentState:
    """
    Build the initial LangGraph state for a user request.
    """

    return {
        "question": question,
        "steps": [],
        "current_step": "",
        "completed_steps": [],
        "answers": [],
        "answer": "",
        "results": [],
        "collaboration_notes": empty_collaboration_notes(),
        "revision_count": 0,
        "timings": {},
        "node_statuses": {},
        "vectorstore": vectorstore,
        "loaded_pdfs": loaded_pdfs or [],
        "chat_history": chat_history
    }
