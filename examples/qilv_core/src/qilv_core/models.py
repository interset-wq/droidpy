"""Typed data objects for the qilv_core binding example."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TrackStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    DONE = "done"


@dataclass
class Track:
    id: int
    title: str
    status: TrackStatus
    created_at: str
