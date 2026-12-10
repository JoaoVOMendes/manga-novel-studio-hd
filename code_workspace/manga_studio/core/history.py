"""Persistent reading history manager tracking last read chapter per work and last page per chapter."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import threading
import time

from manga_studio.config import HISTORY_FILE


def _norm_key(path: Path) -> str:
    """Normalize filesystem path into a case-consistent dictionary key."""
    try:
        resolved = str(Path(path).resolve())
    except Exception:
        resolved = str(Path(path))
    return os.path.normcase(resolved)


@dataclass
class ReadingEntry:
    """Last read position for a chapter or archive."""

    work_key: str
    source_path: str
    title: str
    page_index: int
    total_pages: int
    updated_at: float


class ReadingHistoryManager:
    """Persist and retrieve reading progress per manga work and per individual chapter."""

    def __init__(self, history_file: Path = HISTORY_FILE):
        self.history_file = Path(history_file)
        self._lock = threading.RLock()
        self.entries: dict[str, ReadingEntry] = {}    # keyed by normalized work_dir
        self.chapters: dict[str, ReadingEntry] = {}   # keyed by normalized chapter path
        self.load()

    def load(self) -> None:
        if not self.history_file.exists():
            return
        try:
            raw = json.loads(self.history_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            if "works" in raw or "chapters" in raw:
                self.entries = {
                    k: ReadingEntry(**v) for k, v in raw.get("works", {}).items() if isinstance(v, dict)
                }
                self.chapters = {
                    k: ReadingEntry(**v) for k, v in raw.get("chapters", {}).items() if isinstance(v, dict)
                }
            else:
                # Backwards-compatible migration from v1 flat {work_key: {...}}
                for k, v in raw.items():
                    if isinstance(v, dict):
                        entry = ReadingEntry(**v)
                        nk = _norm_key(Path(entry.work_key))
                        self.entries[nk] = entry
                        ck = _norm_key(Path(entry.source_path))
                        self.chapters[ck] = entry
        except Exception:
            self.entries = {}
            self.chapters = {}

    def save(self) -> None:
        with self._lock:
            try:
                self.history_file.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "works": {k: asdict(v) for k, v in self.entries.items()},
                    "chapters": {k: asdict(v) for k, v in self.chapters.items()},
                }
                tmp = self.history_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.history_file)
            except Exception:
                pass

    @staticmethod
    def _derive_work_dir(source_path: Path, root_dir: Path | None = None) -> Path:
        p = Path(os.path.abspath(source_path))
        if root_dir is not None:
            try:
                root_res = Path(os.path.abspath(root_dir))
                rel = p.relative_to(root_res)
                if rel.parts and rel.parts[0] != "Manga_Downloads_Universal":
                    return root_res / rel.parts[0]
            except ValueError:
                pass
        parent = p.parent
        if parent.name == "_Leitura (CBZ-PDF)" and parent.parent != parent:
            return parent.parent
        return parent

    def record_progress(
        self,
        source_path: Path,
        title: str,
        page_index: int,
        total_pages: int,
        root_dir: Path | None = None,
        persist: bool = True,
    ) -> ReadingEntry:
        """Save current reading page both for this chapter and as the work's latest chapter."""
        p = Path(source_path)
        work_dir = self._derive_work_dir(p, root_dir=root_dir)
        work_key = _norm_key(work_dir)
        chap_key = _norm_key(p)
        entry = ReadingEntry(
            work_key=str(work_dir),
            source_path=str(p),
            title=title,
            page_index=max(0, int(page_index)),
            total_pages=max(1, int(total_pages)),
            updated_at=time.time(),
        )
        with self._lock:
            self.entries[work_key] = entry
            self.chapters[chap_key] = entry
            if persist:
                self.save()
        return entry

    def get_latest(self) -> ReadingEntry | None:
        """Return the most recently updated entry across all works whose path still exists."""
        with self._lock:
            snapshot = list(self.entries.values())
        valid = [e for e in snapshot if Path(e.source_path).exists()]
        if not valid:
            return None
        valid.sort(key=lambda e: e.updated_at, reverse=True)
        return valid[0]

    def get_for_work(self, work_dir: Path) -> ReadingEntry | None:
        """Return saved last-read chapter/page for a specific manga directory."""
        with self._lock:
            entry = self.entries.get(_norm_key(Path(work_dir)))
        if entry and Path(entry.source_path).exists():
            return entry
        return None

    def get_for_chapter(self, source_path: Path) -> ReadingEntry | None:
        """Return saved page progress for a specific chapter path."""
        with self._lock:
            entry = self.chapters.get(_norm_key(Path(source_path)))
        if entry and Path(entry.source_path).exists():
            return entry
        return None
