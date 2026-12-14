"""Versioned snapshot identity with the untagged historical wire format."""
from .component_canonicalization import VERSION as COMPONENT_ID

LEGACY_ID = "paragraphqa-legacy-n3/1"
MODES = ("legacy", "component")
FIELD = "canonicalization"


def identity(document):
    value = document.get(FIELD, LEGACY_ID)
    if value not in (LEGACY_ID, COMPONENT_ID):
        raise ValueError("Unsupported snapshot canonicalization identity")
    return value


def fields(document):
    value = identity(document)
    return {FIELD: value} if value != LEGACY_ID else {}


def require_same(*documents):
    if len({identity(document) for document in documents}) > 1:
        raise ValueError("Incompatible snapshot canonicalization identities")


def add_argument(parser):
    parser.add_argument("--canonicalization", choices=MODES, default="legacy",
                        help="Snapshot canonicalization strategy (default: legacy)")
