from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

EvidenceType = Literal["static", "inferred", "runtime"]
NodeType = Literal["file", "module", "class", "function", "endpoint", "test"]
EdgeType = Literal["imports", "calls", "inherits", "composes", "handles", "tests"]
ImpactTier = Literal["direct", "transitive", "potential"]


class Node(BaseModel):
    id: str
    type: NodeType
    name: str
    file: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    language: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class Edge(BaseModel):
    source: str
    target: str
    type: EdgeType
    evidence: EvidenceType
    confidence: float = Field(ge=0.0, le=1.0)
    file: str
    line: int = Field(ge=1)
    reason: str


class UnresolvedMarker(BaseModel):
    node: str
    file: str
    line: int = Field(ge=1)
    reason: str


class ImpactAffected(BaseModel):
    node_id: str
    tier: ImpactTier
    path: list[str] = Field(default_factory=list)
    evidence_path: list[EvidenceType] = Field(default_factory=list)


class ImpactTestRef(BaseModel):
    node_id: str
    link_type: str
    evidence: EvidenceType


class ImpactResult(BaseModel):
    target: str
    affected: list[ImpactAffected] = Field(default_factory=list)
    tests: list[ImpactTestRef] = Field(default_factory=list)
    untested: list[str] = Field(default_factory=list)
    review: list[UnresolvedMarker] = Field(default_factory=list)
