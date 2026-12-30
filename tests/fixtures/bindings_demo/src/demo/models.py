from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Status(str, Enum):
    NEW = "new"
    DONE = "done"


@dataclass
class Item:
    id: int
    name: str
    status: Status
    labels: list[str]
