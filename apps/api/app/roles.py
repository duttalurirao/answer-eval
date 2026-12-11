"""Which roles may do what. One place to read and change the permission matrix.

Matches the portal design (docs: Portal and UI design → Permissions matrix).
"""

STAFF = frozenset(
    {
        "tenant_admin",
        "management",
        "governance_lead",
        "exam_coordinator",
        "rubric_owner",
        "evaluator",
        "hitl_approver",
        "scanning_operator",
        "auditor",
    }
)

EXAM_SETUP = frozenset({"exam_coordinator"})
QUESTION_SETUP = frozenset({"exam_coordinator", "rubric_owner"})
RUBRIC_AUTHOR = frozenset({"rubric_owner"})
RUBRIC_APPROVER = frozenset({"rubric_owner", "governance_lead"})
SCRIPT_INTAKE = frozenset({"exam_coordinator", "scanning_operator"})
EVALUATION_START = frozenset({"exam_coordinator"})
