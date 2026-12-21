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
