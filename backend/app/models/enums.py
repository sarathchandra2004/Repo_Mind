"""Shared enums for the static-analysis data model (Phase 2), per
docs/DATA_MODEL.md §2. All Postgres-native enum types are created with
lowercase labels matching each member's `.value` — see
AnalysisJobStatus's `values_callable` note in analysis_job.py for why
that must stay in sync with the migration.
"""
import enum


class NodeType(str, enum.Enum):
    """Full documented vocabulary. Phase 2 only ever produces FILE, CLASS,
    FUNCTION, METHOD, and TEST; the conceptual types are reserved for
    Phase 3+ so this enum doesn't need another migration when they land.
    """

    REPOSITORY = "repository"
    SUBSYSTEM = "subsystem"
    CAPABILITY = "capability"
    RESPONSIBILITY = "responsibility"
    MODULE = "module"
    ALGORITHM = "algorithm"
    DIRECTORY = "directory"
    FILE = "file"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    CONFIG = "config"
    TEST = "test"


class EdgeType(str, enum.Enum):
    """Full documented vocabulary. Phase 2 only ever produces DEPENDS_ON,
    CALLS, and TESTED_BY (CONTAINS is represented by `nodes.parent_id`,
    not a row here — see the Phase 2 plan's decision 2).
    """

    CONTAINS = "contains"
    IMPLEMENTS = "implements"
    CONTRIBUTES_TO = "contributes_to"
    DEPENDS_ON = "depends_on"
    CALLS = "calls"
    CONFIGURES = "configures"
    TESTED_BY = "tested_by"
    RELATED_TO = "related_to"


class EvidenceClassification(str, enum.Enum):
    DOCUMENTED = "documented"
    CONFIRMED_BY_CODE = "confirmed_by_code"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class VerificationStatus(str, enum.Enum):
    UNVERIFIED = "unverified"
    AUTO_VALIDATED = "auto_validated"
    CONTRADICTED = "contradicted"
    STALE = "stale"


class ResolutionStatus(str, enum.Enum):
    """Not in docs/DATA_MODEL.md today; added because Phase 2 explicitly
    requires distinguishing resolved/unresolved/ambiguous per edge.
    """

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


class StructuralFactType(str, enum.Enum):
    """Statement-level facts; `structural_facts` is a justified extension
    beyond docs/DATA_MODEL.md (nodes/edges are symbol-granularity only).
    """

    IF = "if"
    FOR = "for"
    WHILE = "while"
    TRY = "try"
    WITH = "with"
    RAISE = "raise"
    RETURN = "return"
    YIELD = "yield"
    AWAIT = "await"
    MATCH = "match"
    ASSIGN = "assign"
    CALL = "call"


class SemanticValidationStatus(str, enum.Enum):
    """Outcome of Phase 3A's structural validation of a generated semantic
    explanation. Not in docs/DATA_MODEL.md; a justified extension for the
    per-claim evidence/source-reference validation Phase 3A requires.
    `VALID` means the explanation passed structural checks only — it does
    NOT mean the semantic content was judged correct.
    """

    VALID = "valid"
    REJECTED_SCHEMA = "rejected_schema"
    REJECTED_EVIDENCE = "rejected_evidence"
    REJECTED_SOURCE_REFERENCE = "rejected_source_reference"
    PROVIDER_ERROR = "provider_error"


class ClaimCategory(str, enum.Enum):
    """What aspect of a node a single explanation claim addresses. Each
    claim carries its own EvidenceClassification; this enum only says
    which field of the explanation the claim belongs to.

    CONDITION/ALGORITHM/ERROR_HANDLING/RELATIONSHIP were added in Phase 3B
    for function-level explanations (docs/DEVELOPMENT_PLAN.md Phase 3B
    categories E/F/H/J) — Phase 3A's node-generic categories below did not
    distinguish these aspects.
    """

    PURPOSE = "purpose"
    RESPONSIBILITY = "responsibility"
    BEHAVIOR = "behavior"
    INPUT = "input"
    OUTPUT = "output"
    SIDE_EFFECT = "side_effect"
    EDGE_CASE = "edge_case"
    IMPLEMENTATION_LOGIC = "implementation_logic"
    CONDITION = "condition"
    ALGORITHM = "algorithm"
    ERROR_HANDLING = "error_handling"
    RELATIONSHIP = "relationship"


class SemanticGenerationJobStatus(str, enum.Enum):
    """Lifecycle of a Phase 3B background job that generates (or
    regenerates) one function/method's semantic explanation. Deliberately
    separate from AnalysisJobStatus — a semantic generation job targets one
    Node, not a whole repository ingestion run, and reuses the same
    claim/poll worker pattern (app/worker/runner.py) independently.
    """

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
