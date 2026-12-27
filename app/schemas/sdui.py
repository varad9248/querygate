from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

SCHEMA_VERSION: Literal["1.0"] = "1.0"


class AnswerComponent(BaseModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    type: Literal["answer"] = "answer"
    delta: str
    done: bool = False


class CitationItem(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    source_filename: str
    snippet: str
    score: float


class CitationListComponent(BaseModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    type: Literal["citation_list"] = "citation_list"
    citations: list[CitationItem]
    dropped_hallucinated_ids: list[str] = Field(default_factory=list)


class AbstainNoticeComponent(BaseModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    type: Literal["abstain_notice"] = "abstain_notice"
    message: str
    reason: str
    top_score: float | None = None
    threshold: float


class ApprovalCardComponent(BaseModel):
    """Typed SDUI payload referencing a server-persisted PENDING approval request."""

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    type: Literal["approval_card"] = "approval_card"
    approval_id: str
    tool_name: str
    summary: str
    idempotency_key: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    status: Literal["PENDING", "APPROVED", "REJECTED", "EXECUTED", "FAILED"] = "PENDING"


class ErrorComponent(BaseModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    type: Literal["error"] = "error"
    code: str
    message: str


SDUIComponent = Annotated[
    AnswerComponent
    | CitationListComponent
    | AbstainNoticeComponent
    | ApprovalCardComponent
    | ErrorComponent,
    Field(discriminator="type"),
]

_SDUI_ADAPTER: TypeAdapter[SDUIComponent] = TypeAdapter(SDUIComponent)


def validate_sdui_component(component: SDUIComponent) -> SDUIComponent:
    """Validate an SDUI payload against the strict 5-component v1.0 contract."""
    return _SDUI_ADAPTER.validate_python(component)


def format_sse_event(component: SDUIComponent) -> str:
    """Validate and serialize an SDUI component as an SSE event frame."""
    validated = validate_sdui_component(component)
    return f"event: {validated.type}\ndata: {validated.model_dump_json()}\n\n"
