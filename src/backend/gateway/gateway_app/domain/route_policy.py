import re
from dataclasses import dataclass
from enum import StrEnum


class RouteMatchStatus(StrEnum):
    MATCHED = "matched"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"


@dataclass(frozen=True)
class RoutePolicy:
    method: str
    template: str
    public: bool = False
    allowed_roles: frozenset[str] = frozenset()
    upstream: str = "local"

    def _compile_regex(self) -> re.Pattern[str]:
        escaped = re.sub(r"\{[A-Za-z0-9_]+\}", r"[^/]+", self.template)
        return re.compile(f"^{escaped}$")

    def matches_path(self, normalized_path: str) -> bool:
        return bool(self._compile_regex().match(normalized_path))


@dataclass(frozen=True)
class RouteMatchResult:
    status: RouteMatchStatus
    policy: RoutePolicy | None = None
    allowed_methods: tuple[str, ...] = ()


def normalize_path(raw_path: str) -> str:
    collapsed = re.sub(r"/{2,}", "/", raw_path)
    if len(collapsed) > 1 and collapsed.endswith("/"):
        collapsed = collapsed[:-1]
    return collapsed


def match_route(method: str, raw_path: str, policies: tuple[RoutePolicy, ...]) -> RouteMatchResult:
    norm = normalize_path(raw_path)
    upper_method = method.upper()
    path_matches: list[RoutePolicy] = []

    for policy in policies:
        if policy.matches_path(norm):
            path_matches.append(policy)
            if policy.method.upper() == upper_method:
                return RouteMatchResult(status=RouteMatchStatus.MATCHED, policy=policy)

    if path_matches:
        return RouteMatchResult(
            status=RouteMatchStatus.METHOD_NOT_ALLOWED,
            allowed_methods=tuple(sorted({p.method.upper() for p in path_matches})),
        )
    return RouteMatchResult(status=RouteMatchStatus.NOT_FOUND)
