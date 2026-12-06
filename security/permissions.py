"""A small permission policy kept independent from request interpretation."""

from dataclasses import dataclass
from enum import IntEnum


class RiskLevel(IntEnum):
    """Increasing levels of action risk, based on the project blueprint."""

    OBSERVE = 0
    SAFE = 1
    CONTROLLED = 2
    SENSITIVE = 3


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str


class PermissionPolicy:
    """Allow observation and safe actions; deny higher risk by default."""

    def check(self, risk_level: RiskLevel, *, approved: bool = False) -> PermissionDecision:
        if risk_level <= RiskLevel.SAFE:
            return PermissionDecision(True, "This action is allowed by the current policy.")
        if approved:
            return PermissionDecision(True, "The action was approved for this request.")
        return PermissionDecision(
            False,
            "This action requires explicit approval.",
        )
