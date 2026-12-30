from __future__ import annotations

from typing import Callable, Optional

from .models import Item, Status


def make_item(
    name: str,
    count: int,
    ratio: float,
    enabled: bool,
    tags: list[str],
    meta: dict[str, int],
    payload: bytes,
    status: Status,
) -> Item:
    return Item(count, name, status, tags)


def list_items(flag: bool) -> list[Item]:
    return [Item(1, "one", Status.NEW, ["a"])]


def find_item(item_id: int) -> Optional[Item]:
    return None


def tick(callback: Callable[[int, str], bool]) -> None:
    callback(1, "tick")


def make_formatter(prefix: str) -> Callable[[str], str]:
    return lambda value: prefix + value


class Store:
    def __init__(self, root: str, limit: int) -> None:
        self.root = root
        self.limit = limit

    def add(self, item: Item) -> None:
        self.root = self.root + item.name

    def get(self, item_id: int) -> Optional[Item]:
        return None

    @property
    def size(self) -> int:
        return self.limit

    @property
    def label(self) -> str:
        return self.root

    @label.setter
    def label(self, value: str) -> None:
        self.root = value

    def close(self) -> None:
        pass
