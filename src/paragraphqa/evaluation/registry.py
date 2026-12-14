"""Availability and reporting policy for the 30 November 2026 specification."""

DEFERRED = {
    "M05": "Needs attested surface forms grouped by grounded parent.",
    "M06": "Needs the comparable mention corpus and schema component frequencies.",
    "M07": "Needs natural questions, aligned gold mentions and a pinned candidate/linking protocol.",
    "M09": "Needs a frozen train/test release, schema and composition keys, and a documented inverse map.",
    "M10": "Needs rule-application frequencies and weighted derivation DAG provenance.",
    "M11": "Needs independent human answer audits with questions and dated facts.",
    "M12": "Needs natural questions and two independent human ratings.",
    "M13": "Small ORG deletion control available; dataset-level runs require a declared admissible deletion family and execution budget.",
    "M19": "Needs released splits, parent IDs and surface forms.",
    "M21": "Needs a named system and its answer and logical-form predictions.",
    "M22": "Needs retrieval outputs and the relevant frozen evidence references.",
    "M23": "Needs a frozen named reader and gold-evidence outcomes.",
    "M24": "Needs paired answer and retrieval predictions and joint witness checks.",
    "M25": "Needs matched natural questions and normalized POS sequences.",
    "M26": "Needs a pinned topic taxonomy and annotated units.",
    "M27": "Needs explicit generation seeds and adjudicable natural questions.",
    "M28": "Needs predictions and the specified semantic judge.",
}

IMPLEMENTED = ("M01", "M02", "M03", "M04", "M08", "M14", "M15", "M16", "M17", "M18", "M20")
SYSTEM = ("M21", "M22", "M23", "M24", "M28")
