"""Read-only viewer of the demo database and local logs.
  py -3.12 demo/view.py             the facts that are stored, with their dates
  py -3.12 demo/view.py --gone      search every table, the database file and the logs for the forgotten words
It never writes, never reads .env, and the search prints counts only: no stored text and no search word."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "runs" / "demo"
FORGOTTEN = ("quillon", "91 lakh")      # made-up demo data


def connect():
    db = sqlite3.connect(f"file:{(ROOT / 'memory.db').as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def facts():
    rows = connect().execute("SELECT * FROM claims WHERE status != 'quarantined' ORDER BY observed_at").fetchall()
    print(f"{len(rows)} stored facts")
    for r in rows:
        print(f"  {r['predicate']:13} {r['qualifier'][:28]:28} value={r['value'][:34]!s:34} {r['status']:9} "
              f"from {r['valid_from'][:16]} to {(r['valid_to'] or '-')[:16]}")


def gone():
    db, total = connect(), 0
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        try:
            rows = db.execute(f'SELECT * FROM "{table}"').fetchall()
        except sqlite3.Error:
            print(f"  table {table}: not readable here")
            continue
        hits = sum(any(w in " ".join(str(v) for v in tuple(r)).lower() for w in FORGOTTEN) for r in rows)
        total += hits
        print(f"  table {table:24} rows={len(rows):4}  rows with a forgotten word={hits}")
    files = [ROOT / "memory.db", *sorted((ROOT / "obs").rglob("*.jsonl")), *sorted(ROOT.glob("server*.log"))]
    bad = [f for f in files if f.exists() and any(w.encode() in f.read_bytes().lower() for w in FORGOTTEN)]
    print(f"  raw bytes: {len(files)} files checked (database file and local logs), files with a forgotten word={len(bad)}")
    for f in bad:
        print(f"    FOUND in {f.relative_to(ROOT)}")
    print("RESULT:", "not found" if not total and not bad else "FOUND (expected before step 4, a failure after it)")


gone() if "--gone" in sys.argv else facts()
