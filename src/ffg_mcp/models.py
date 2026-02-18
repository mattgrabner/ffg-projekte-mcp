"""Data models for grants and filters."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FilterOption:
    """Single option within a filter dimension (e.g. one topic or target group)."""

    id: str
    label: str
    count: int | None = None


@dataclass
class FilterDimension:
    """One filter dimension (e.g. topic, target group) with its options."""

    name: str
    param: str
    options: list[FilterOption] = field(default_factory=list)


@dataclass
class Grant:
    """Summary of one grant/call from the listing."""

    title: str
    url: str
    snippet: str = ""
    deadline: str | None = None
    status: str | None = None
    grant_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "deadline": self.deadline,
            "status": self.status,
            "grant_id": self.grant_id,
        }
