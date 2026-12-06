# One-off scripts

Kept for the record and for a rerun by hand, never run by a workflow or the nightly Mac job.
Each `cd`s to the repository root itself, so run it from anywhere.

- `run_ocr_recapture.sh` — the Oct 2026 full-page OCR recapture of documents the first OCR
  pass cut at 6 pages; see docs/DATA.md, "Generated and OCR'd content", before running it
  on a fresh `data/`.
- `run_extraction_cycles.sh` — the Aug 2026 first full `extract_text.py` pass, in work
  chunks with rests between them. The nightly Mac job now reads new documents itself.

Moved out of `scripts/` in Dec 2026 (audit T4).
