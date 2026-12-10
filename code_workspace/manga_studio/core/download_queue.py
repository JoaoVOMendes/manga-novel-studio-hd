"""Persistent download queue manager for MangaDex chapters and universal URLs."""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import threading
import time
import uuid

from manga_studio.config import QUEUE_FILE


@dataclass
class QueueItem:
    """Single queued download job."""

    id: str
    kind: str  # "mangadex_chapter" | "universal_url"
    title: str
    chapter: str = ""
    manga_id: str = ""
    chapter_id: str = ""
    lang: str = "pt-br"
    source: str = "mangadex"
    dest_dir: str = ""
    url: str = ""
    auto_upscale: bool = False
    auto_cbz: bool = False
    auto_cbz_dupla: bool = False
    auto_pdf: bool = False
    delete_original: bool = False
    skip_existing: bool = True
    status: str = "pending"  # "pending" | "running" | "done" | "skipped" | "error" | "cancelled"
    error_message: str = ""
    created_at: float = field(default_factory=time.time)


class DownloadQueueManager:
    """Thread-safe persistent queue for batching downloads across works."""

    def __init__(self, queue_file: Path = QUEUE_FILE):
        self.queue_file = Path(queue_file)
        self._lock = threading.Lock()
        self.items: list[QueueItem] = []
        self.load()

    def load(self) -> None:
        if not self.queue_file.exists():
            return
        try:
            raw = json.loads(self.queue_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self.items = [QueueItem(**entry) for entry in raw]
                for it in self.items:
                    if it.status == "running":
                        it.status = "pending"
        except Exception:
            self.items = []

    def save(self) -> None:
        try:
            self.queue_file.parent.mkdir(parents=True, exist_ok=True)
            data = [asdict(it) for it in self.items]
            self.queue_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def enqueue_mangadex_chapters(
        self,
        manga_title: str,
        manga_id: str,
        chapters: list[dict],
        lang: str,
        source: str = "mangadex",
        dest_dir: str = "",
        auto_upscale: bool = False,
        auto_cbz: bool = False,
        auto_cbz_dupla: bool = False,
        auto_pdf: bool = False,
        delete_original: bool = False,
        skip_existing: bool = True,
    ) -> int:
        """Add selected chapters to queue, avoiding duplicate pending chapter IDs."""
        added = 0
        with self._lock:
            existing_pending = {
                it.chapter_id for it in self.items if it.kind == "mangadex_chapter" and it.status == "pending"
            }
            for ch in chapters:
                ch_id = ch.get("id", "")
                if ch_id and ch_id in existing_pending:
                    continue
                self.items.append(
                    QueueItem(
                        id=uuid.uuid4().hex[:10],
                        kind="mangadex_chapter",
                        title=manga_title,
                        chapter=str(ch.get("chapter", "")),
                        manga_id=manga_id,
                        chapter_id=ch_id,
                        lang=lang,
                        source=source,
                        dest_dir=dest_dir,
                        auto_upscale=auto_upscale,
                        auto_cbz=auto_cbz,
                        auto_cbz_dupla=auto_cbz_dupla,
                        auto_pdf=auto_pdf,
                        delete_original=delete_original,
                        skip_existing=skip_existing,
                    )
                )
                if ch_id:
                    existing_pending.add(ch_id)
                added += 1
            self.save()
        return added

    def enqueue_url(
        self,
        url: str,
        auto_upscale: bool = False,
        auto_cbz: bool = False,
        auto_cbz_dupla: bool = False,
        auto_pdf: bool = False,
    ) -> QueueItem:
        """Add a gallery-dl URL job to the queue."""
        item = QueueItem(
            id=uuid.uuid4().hex[:10],
            kind="universal_url",
            title=url,
            url=url,
            auto_upscale=auto_upscale,
            auto_cbz=auto_cbz,
            auto_cbz_dupla=auto_cbz_dupla,
            auto_pdf=auto_pdf,
        )
        with self._lock:
            self.items.append(item)
            self.save()
        return item

    def next_pending(self) -> QueueItem | None:
        """Return and mark the next pending item as running."""
        with self._lock:
            for it in self.items:
                if it.status == "pending":
                    it.status = "running"
                    self.save()
                    return it
        return None

    def mark_status(self, item_id: str, status: str, error_message: str = "") -> None:
        """Update item status and persist queue."""
        with self._lock:
            for it in self.items:
                if it.id == item_id:
                    it.status = status
                    it.error_message = error_message
                    break
            self.save()

    def clear_finished(self) -> int:
        """Remove completed, skipped, cancelled, and failed items from queue."""
        with self._lock:
            before = len(self.items)
            self.items = [it for it in self.items if it.status in ("pending", "running")]
            self.save()
            return before - len(self.items)

    def remove_item(self, item_id: str) -> bool:
        """Remove a specific item from the queue by ID."""
        with self._lock:
            before = len(self.items)
            self.items = [it for it in self.items if it.id != item_id]
            if len(self.items) != before:
                self.save()
                return True
            return False

    def move_item(self, item_id: str, direction: int) -> bool:
        """Move item up (direction=-1) or down (direction=+1) in queue order."""
        with self._lock:
            idx = next((i for i, it in enumerate(self.items) if it.id == item_id), -1)
            if idx < 0:
                return False
            new_idx = idx + direction
            if not (0 <= new_idx < len(self.items)):
                return False
            self.items[idx], self.items[new_idx] = self.items[new_idx], self.items[idx]
            self.save()
            return True

    def clear_all(self) -> None:
        """Remove all items from queue."""
        with self._lock:
            self.items.clear()
            self.save()

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for it in self.items if it.status == "pending")

    def snapshot(self) -> list[QueueItem]:
        with self._lock:
            return list(self.items)
