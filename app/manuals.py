"""Manual text extraction and full-text search (SQLite FTS5)."""
import re
import sqlite3
from pathlib import Path

from . import db

try:
    from pypdf import PdfReader
except ImportError:  # the app still runs; manuals just won't be searchable
    PdfReader = None

INDEXABLE = {".pdf", ".txt"}


def extract_pages(path):
    """Return [(page_number, text)] for a PDF or text file, or None if the type isn't indexable."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        if PdfReader is None:
            raise RuntimeError("pypdf is not installed")
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise RuntimeError("PDF is password protected")
        return [(n, page.extract_text() or "") for n, page in enumerate(reader.pages, 1)]
    if ext == ".txt":
        return [(1, path.read_text(encoding="utf-8", errors="replace"))]
    return None


def index_manual(conn, manual_id, path):
    """(Re)build a manual's search rows. Returns the resulting text_status."""
    try:
        conn.execute("DELETE FROM manual_fts WHERE manual_id = ?", (manual_id,))
        pages = extract_pages(path)
        if pages is None:
            status, count = "skipped", None
        else:
            rows = [(manual_id, n, t) for n, t in pages if t.strip()]
            conn.executemany("INSERT INTO manual_fts (manual_id, page, text) VALUES (?, ?, ?)", rows)
            # A PDF with pages but no extractable text is usually a scan and would need OCR.
            status, count = ("indexed" if rows else "no_text"), len(pages)
    except Exception:
        status, count = "failed", None
    db.set_manual_index(conn, manual_id, status, count)
    return status


def search(conn, query, limit=30):
    """Prefix search across all indexed manuals; snippets mark matches with \\x01 and \\x02."""
    terms = re.findall(r"\w+", query or "")
    if not terms:
        return []
    match = " ".join(f'"{t}"*' for t in terms)
    sql = ("SELECT manuals.id AS manual_id, manuals.title AS title, manuals.vehicle_id AS vehicle_id, "
           "manual_fts.page AS page, snippet(manual_fts, 2, char(1), char(2), '…', 14) AS snippet "
           "FROM manual_fts JOIN manuals ON manuals.id = manual_fts.manual_id "
           "WHERE manual_fts MATCH ? ORDER BY rank LIMIT ?")
    return [dict(r) for r in conn.execute(sql, (match, limit))]
