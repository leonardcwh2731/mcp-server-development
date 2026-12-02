"""Read-only access to the synthetic dataset the lookup tools answer from.

In production this is a database client that only runs SELECTs. Here it is a JSON file loaded
once into immutable tuples, so a tool cannot change what the next call sees.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Tuple

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "data" / "sample"


@dataclass(frozen=True)
class Dataset:
    clients: Tuple[Mapping[str, Any], ...]
    contacts: Tuple[Mapping[str, Any], ...]


def freeze(rows: Any) -> Tuple[Mapping[str, Any], ...]:
    """Turn a list of dicts into a tuple of read-only mappings."""
    return tuple(MappingProxyType(dict(r)) for r in rows)


def load(path: Path = SAMPLE_DIR / "dataset.json") -> Dataset:
    """Load the dataset file. Rows come back as read-only mappings."""
    raw = json.loads(Path(path).read_text())
    return Dataset(clients=freeze(raw["clients"]), contacts=freeze(raw["contacts"]))
