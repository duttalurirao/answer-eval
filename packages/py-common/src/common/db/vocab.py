"""Fixed vocabularies used in CHECK constraints and in API validation.

Change a value here AND add a migration that updates the matching CHECK constraint.
"""

ORGANIZATION_KINDS = ("school_group", "university", "board", "coaching", "single_institution")
INSTITUTION_KINDS = ("school", "college", "university", "coaching")
UNIT_KINDS = ("department", "program", "grade", "section", "batch")
USER_STATUSES = ("invited", "active", "disabled")
ROLES = (
    "tenant_admin",
    "management",
    "governance_lead",
    "exam_coordinator",
    "rubric_owner",
    "evaluator",
    "hitl_approver",
    "scanning_operator",
    "student",
    "parent",
    "auditor",
)
SCOPE_TYPES = ("organization", "institution", "unit")
STUDENT_STATUSES = ("active", "left")
GUARDIAN_RELATIONSHIPS = ("mother", "father", "guardian", "other")
CONSENT_PURPOSES = ("evaluation", "analytics", "parent_reports", "research")
CONSENT_METHODS = ("in_app_otp", "signed_form", "institution_record")
POLICY_STATUSES = ("draft", "approved", "retired")
EXAM_KINDS = ("unit_test", "internal", "mid_term", "term_end", "mock", "external")
EXAM_STATUSES = (
    "draft",
    "setup",
    "ready",
    "evaluating",
    "in_review",
    "approved",
    "released",
    "archived",
)
QUESTION_TYPES = (
    "objective",
    "short_answer",
    "long_answer",
    "numerical",
    "derivation",
    "diagram",
    "essay",
)
DIFFICULTY_TIERS = ("easy", "medium", "hard")
RUBRIC_STATUSES = ("draft", "ai_draft", "approved", "superseded")
RUBRIC_SOURCES = ("teacher", "ai_generated", "ai_edited")
SCRIPT_STATUSES = (
    "uploaded",
    "integrity_failed",
    "processing",
    "graded",
    "in_review",
    "approved",
    "released",
    "withdrawn",
)
PAGE_STATUSES = ("received", "ok", "rescan_requested", "replaced")
MAPPED_BY = ("model", "human")
MODEL_CALL_OUTCOMES = ("success", "error", "timeout", "refused")
GRADER_ROLES = ("grader_a", "grader_b", "adjudicator")
MARK_SOURCES = ("auto_final", "adjudicated", "human_review", "re_evaluation", "teacher_entry")
HUMAN_MARK_SOURCES = ("human_review", "re_evaluation", "teacher_entry")
REVIEW_REASONS = (
    "disagreement",
    "low_confidence",
    "illegible",
    "out_of_rubric",
    "diagram",
    "boundary",
    "audit_sample",
    "re_evaluation",
)
REVIEW_STATUSES = ("open", "in_progress", "done", "cancelled")
APPROVAL_KINDS = ("rubric_set", "batch_signoff", "release")
REEVAL_STATUSES = ("submitted", "in_review", "upheld", "revised", "rejected")
ACTOR_TYPES = ("user", "system", "agent")
KNOWLEDGE_SOURCES = ("syllabus", "textbook", "notes", "rubric", "resource")

EMBEDDING_DIMENSIONS = 1024
