"""Load the lists once and cache the built index next to the raw files."""

from __future__ import annotations

import os
import pickle
from pathlib import Path

from .matcher import Index
from .screen import Screener
from .sources import list_dates, load_all

DEFAULT_DATA = Path(os.getenv("CONTRAPARTE_DATA", "data/raw"))


def load_screener(folder: Path | str = DEFAULT_DATA) -> Screener:
    folder = Path(folder)
    cache = folder / "index.pkl"
    raws = [p for p in folder.iterdir() if p.suffix in {".csv", ".xml"}]
    if not raws:
        raise FileNotFoundError(f"No hay listas en {folder}. Ejecute: python -m contraparte fetch")
    newest = max(p.stat().st_mtime for p in raws)
    if cache.exists() and cache.stat().st_mtime > newest:
        with open(cache, "rb") as f:
            index = pickle.load(f)
    else:
        index = Index(load_all(folder))
        index.save(cache)
    return Screener(index, list_dates(folder))
