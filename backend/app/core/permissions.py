"""Role -> permission mapping (the single source of truth for RBAC).

Endpoints never check roles directly; they ask for a permission.
Changing who can do what is a one-line edit here.
"""
from enum import Enum


class Role(str, Enum):
    SUPER_ADMIN = "super_admin"
    ORG_ADMIN = "org_admin"
    QUALITY_MANAGER = "quality_manager"
    REVIEWER = "reviewer"
    SUPPORT_AGENT = "support_agent"


class Perm(str, Enum):
    # platform
    ORG_MANAGE = "org:manage"
    ANALYTICS_PLATFORM = "analytics:platform"
    # organization
    USER_MANAGE = "user:manage"
    CONVERSATION_UPLOAD = "conversation:upload"
    CONVERSATION_VIEW_ALL = "conversation:view_all"
    CONVERSATION_VIEW_OWN = "conversation:view_own"
    KB_MANAGE = "kb:manage"
    KB_READ = "kb:read"
    CRITERIA_MANAGE = "criteria:manage"
    CRITERIA_READ = "criteria:read"
    PROMPT_MANAGE = "prompt:manage"
    PROMPT_READ = "prompt:read"
    EVAL_RUN = "eval:run"
    EVAL_RUN_BATCH = "eval:run_batch"
    EVAL_VIEW_ALL = "eval:view_all"
    EVAL_VIEW_OWN_REVIEWED = "eval:view_own_reviewed"
    REVIEW_WRITE = "review:write"
    PLAYGROUND_USE = "playground:use"
    DATASET_MANAGE = "dataset:manage"
    REGRESSION_RUN = "regression:run"
    CONFIG_PROMOTE = "config:promote"
    OBSERVABILITY_READ = "observability:read"
    ANALYTICS_ORG = "analytics:org"
    ANALYTICS_PERSONAL = "analytics:personal"
    COST_READ = "cost:read"


_CONFIGURE = {
    Perm.CONVERSATION_UPLOAD, Perm.CONVERSATION_VIEW_ALL,
    Perm.KB_MANAGE, Perm.KB_READ,
    Perm.CRITERIA_MANAGE, Perm.CRITERIA_READ,
    Perm.PROMPT_MANAGE, Perm.PROMPT_READ,
    Perm.EVAL_RUN, Perm.EVAL_RUN_BATCH, Perm.EVAL_VIEW_ALL,
    Perm.PLAYGROUND_USE, Perm.REGRESSION_RUN, Perm.CONFIG_PROMOTE,
    Perm.OBSERVABILITY_READ, Perm.ANALYTICS_ORG, Perm.COST_READ,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Perm]] = {
    # Super admin can do everything except act as a human reviewer.
    Role.SUPER_ADMIN: frozenset(set(Perm) - {Perm.REVIEW_WRITE, Perm.CONVERSATION_VIEW_OWN,
                                             Perm.EVAL_VIEW_OWN_REVIEWED, Perm.ANALYTICS_PERSONAL}),
    Role.ORG_ADMIN: frozenset(_CONFIGURE | {Perm.USER_MANAGE}),
    Role.QUALITY_MANAGER: frozenset(_CONFIGURE | {Perm.REVIEW_WRITE, Perm.DATASET_MANAGE}),
    Role.REVIEWER: frozenset({
        Perm.CONVERSATION_VIEW_ALL, Perm.KB_READ, Perm.CRITERIA_READ, Perm.PROMPT_READ,
        Perm.EVAL_RUN, Perm.EVAL_VIEW_ALL, Perm.REVIEW_WRITE, Perm.PLAYGROUND_USE,
        Perm.DATASET_MANAGE, Perm.REGRESSION_RUN, Perm.OBSERVABILITY_READ, Perm.ANALYTICS_ORG,
    }),
    Role.SUPPORT_AGENT: frozenset({
        Perm.CONVERSATION_VIEW_OWN, Perm.EVAL_VIEW_OWN_REVIEWED, Perm.ANALYTICS_PERSONAL,
    }),
}


def has_permission(role: Role, perm: Perm) -> bool:
    return perm in ROLE_PERMISSIONS[role]
