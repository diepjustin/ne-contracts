"""Generate a plain-English AI summary for every OCR'd document.

Unlike extract_scope.py, this is deliberately generative: it asks a local
LLM to describe what a document is and what it's for, rather than lifting
the state's own words verbatim. That is a different kind of claim than
everything else this project publishes, and it is only defensible because
of how it is presented -- every summary this script produces is meant to
ship labeled as AI-generated and unverified, a pointer toward the source
document rather than a fact to cite. There is no verification pass here
(that is the whole reason this exists: OCR'd documents are the ones nobody
has read), so nothing downstream should treat this output as ground truth.

Runs entirely against data/ocr_pilot.jsonl's already-captured OCR text --
no network fetch, no re-OCR. That file's "text" field exists specifically so
a pass like this one never has to re-run the (expensive) OCR step just to
try a different question against the same transcript.

Uses a local model via Ollama (gemma3:12b since Dec 2026), not a paid API:
    brew install ollama
    OLLAMA_NUM_PARALLEL=1 ollama serve &
    ollama pull gemma3:12b

Chosen on 23 Dec 2026 over llama3.1:8b-instruct-q4_K_M (Oct-Dec 2026), phi4,
qwen3:8b/14b, gemma3:12b under MLX and Apple's on-device model, on 200 OCR'd
documents scored blind: on the 156 that are not cancelled/deleted notices, 7
summaries made a claim the text does not support, against Llama's 11, at 10.1 s a
document. phi4 and qwen3:14b scored 5 at twice the time. Gemma fills most of the
M2 Pro's 16 GB, so it runs one request at a time with a 4,096-token context: two
at a time with the default context took 22.6 s a document and 94 of 200 requests
ran past 20 s, one at a time none did.

Cancelled and deleted notices (NOTICE below; about a fifth of all OCR texts) never
reach the model. They are recorded unclear by rule: Llama summarized 40 of 44 of
them in the same test, as "a cancelled document" at best.

--redo re-summarizes documents whose newest summary came from another model, in
slices (--hours), for scripts/run_summary_redo.sh. A redo appends; the newest
record for a token is the one the build publishes, unclear included.

Same append-only, skip-what's-done checkpoint shape as every other script
in this pipeline, keyed on the OCR text's own token:

    python3 scripts/generate_ai_summaries.py --status
    python3 scripts/generate_ai_summaries.py

To split the backlog across two machines (e.g. this one is GPU/RAM-bound
running Ollama for another job too), pass --shard I/N on each: every
document is assigned to exactly one shard by a stable hash of its token, so
running --shard 0/2 on one machine and --shard 1/2 on another covers the
whole backlog once each with no overlap. Each machine needs its own copy of
data/ocr_pilot.jsonl and writes its own data/ai_summaries.jsonl; merge the
two output files (they're disjoint by tok, so a plain concatenation is
enough) once both finish.

    python3 scripts/generate_ai_summaries.py --shard 0/2
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ocr_io  # noqa: E402 -- torn-line-safe reading, the run lock, the exit rule

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN_JSONL = os.path.join(ROOT, "data", "ocr_pilot.jsonl")
OUT_JSONL = os.path.join(ROOT, "data", "ai_summaries.jsonl")

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "gemma3:12b"

# One request at a time, matching OLLAMA_NUM_PARALLEL=1 in run_ocr_catchup.sh: on
# 16 GB a second concurrent Gemma request swapped and doubled latency (23 Dec 2026).
# More script-side workers than server slots only queue.
DEFAULT_WORKERS = 1

# Set explicitly: Ollama sizes its default context from the memory it finds. A
# prompt at MAX_INPUT_CHARS averages about 820 tokens, so 4,096 leaves ample room
# and keeps Gemma's KV cache small enough not to swap.
NUM_CTX = 4096

# What the rule records instead of a model name, so a page or a later pass can tell
# "the notice rule said so" from "the model gave up".
NOTICE_RULE = "rule:notice"

# The whole text of a cancelled or deleted record, as the state's form prints it,
# once or once a page. Matched against all of it: a real document that mentions a
# cancellation somewhere is still summarized.
NOTICE = re.compile(
    r"(?:(?:this\s+)?(?:document|purchase\s+order|p\.?\s?o\.?|contract|record)\s*"
    r"(?:has\s+been|was|is)?\s*(?:cancell?ed|deleted)"
    r"|(?:cancell?ed|deleted)\s+(?:document|purchase\s+order|p\.?\s?o\.?|contract))[\s.!:-]*",
    re.IGNORECASE)

CHECKPOINT_EVERY = 20

# How much of a document's OCR text reaches the model. It matched
# extract_text.STORE_CHARS (4000) when this was written, because ocr_pilot.py
# never captured more than that per document. Since 2026-09-17 it captures up to
# DEFAULT_STORE_CHARS (100,000) characters and 200 pages, so this is now a
# separate and much smaller cap: of the 105,460 OCR'd documents 48.7% are longer
# than it, and about three quarters of all OCR'd characters lie beyond it and are
# never sent. Raised from 3000 on 2026-09-17 after a production regression across
# 4,620 records found real, measurable per-character cost.
#
# Raising it again needs options.num_ctx set explicitly too: Ollama's default
# context is derived from the VRAM it finds (4096 tokens here), a prompt at this
# cap averages about 820 tokens, and noisy OCR tokenises densely. Whether longer
# input makes better summaries has not been measured.
MAX_INPUT_CHARS = 4000

# The model returns this literal token rather than guessing when the OCR
# text is too garbled to summarize confidently -- validated in a 10-document
# manual test before this script was written. Stored as unclear=true rather
# than discarded, so a later pass can tell "tried and gave up" apart from
# "never attempted".
UNCLEAR_TOKEN = "UNCLEAR"

PROMPT_TEMPLATE = """You are helping summarize Nebraska state government contract documents for a public transparency database. The text below was extracted by OCR from a scanned document and may contain scanning errors.

Write ONE concise, factual sentence (max 40 words) describing what this document is and what it's for. Use only information present in the text. If the OCR text is too garbled or unclear to summarize confidently, respond with exactly: UNCLEAR

Document text:
---
{text}
---

One-sentence summary:"""


def ollama_available():
    try:
        urllib.request.urlopen("http://localhost:11434/api/version", timeout=5)
        return True
    except (urllib.error.URLError, OSError):
        return False


def model_pulled():
    """True when Ollama lists MODEL. A server without it answers every request with an
    error, and before Dec 2026 each was recorded as that document's summary failing."""
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5) as resp:
            names = {m.get("name") for m in json.loads(resp.read()).get("models", [])}
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return MODEL in names


def failed(record):
    return "error" in record


def is_notice(text):
    """True when the whole OCR text is a cancelled or deleted notice, nothing else."""
    rest = NOTICE.sub(" ", text)
    return bool(text.strip()) and not re.search(r"[A-Za-z0-9]", rest)


def summarize(text):
    prompt = PROMPT_TEMPLATE.format(text=text[:MAX_INPUT_CHARS])
    payload = json.dumps({
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 100, "num_ctx": NUM_CTX},
    }).encode()
    req = urllib.request.Request(
        OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())["response"].strip()


def load_source_texts():
    """{tok: (doc, text)} for every document ocr_pilot.jsonl actually OCR'd.

    Last entry wins per token, same rule as every other checkpoint reader in
    this pipeline -- ocr_pilot.jsonl is append-only too.

    That file belongs to ocr_pilot.py, so a torn last line (one a killed OCR run
    left, or one still being written) is skipped here, never parsed and never
    cut: ocr_pilot.py repairs its own file the next time it loads it. It used
    to be json.loads'd like any other line, and the whole step died on it.
    """
    texts = {}
    if not os.path.exists(IN_JSONL):
        raise SystemExit(f"missing {IN_JSONL} -- run scripts/ocr_pilot.py first")

    def torn(number, blob):
        print(f"    Note: {IN_JSONL} ends mid-write (line {number}, {len(blob)} bytes); "
              "skipping it. That document is summarized once its OCR record is whole.")

    for _number, r in ocr_io.iter_jsonl(IN_JSONL, on_torn=torn):
        tok = r.get("tok")
        v = (r.get("engines") or {}).get("vision") or {}
        text = v.get("text")
        if tok and text:
            texts[tok] = (r["doc"], text)
    return texts


def load_checkpoint(latest=None):
    """{tok: newest record}. Given a dict as `latest`, it is also filled with
    {tok: newest record that is not an error}: what the build publishes, and what
    --redo asks about."""
    store = {}
    if not os.path.exists(OUT_JSONL):
        return store
    with open(OUT_JSONL, "rb") as f:
        raw = f.readlines()
    offset = 0
    for i, blob in enumerate(raw):
        start, offset = offset, offset + len(blob)
        line = blob.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            if i != len(raw) - 1:
                raise
            print(f"    Note: {OUT_JSONL} ends mid-write; truncating {len(blob)} bytes "
                  "of a partial line. That document is simply retried.")
            os.truncate(OUT_JSONL, start)
            break
        tok = rec.get("tok")
        if not tok:
            # A worker that died leaves a record with no token ({"crash": ...} or
            # {"error": ...}). Indexing it raised KeyError, and every later run
            # died the same way until someone edited the file by hand.
            print(f"    Warning: {OUT_JSONL} line {i + 1} has no token (a crashed worker's "
                  "record); skipping it.")
            continue
        store[tok] = rec
        if latest is not None and not failed(rec):
            latest[tok] = rec
    return store


def append_checkpoint(records):
    ocr_io.append_jsonl(OUT_JSONL, records)


def shard_of(tok, n):
    """Stable 0..n-1 bucket for tok -- independent of process/machine, unlike
    Python's salted built-in hash(), so --shard I/N partitions identically
    everywhere it's run."""
    return int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % n


def parse_shard(spec):
    i, n = spec.split("/")
    i, n = int(i), int(n)
    if not (0 <= i < n):
        raise argparse.ArgumentTypeError(f"shard index must satisfy 0 <= I < N, got {spec}")
    return i, n


def summarize_one(tok, doc, text):
    if is_notice(text):
        return {"tok": tok, "doc": doc, "model": NOTICE_RULE, "seconds": 0, "unclear": True,
                "summary": None,
                "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    t0 = time.time()
    try:
        response = summarize(text)
    except Exception as e:
        return {"tok": tok, "doc": doc, "error": str(e)[:200]}
    seconds = round(time.time() - t0, 2)
    unclear = response.strip() == UNCLEAR_TOKEN
    return {
        "tok": tok, "doc": doc, "model": MODEL, "seconds": seconds,
        "unclear": unclear,
        "summary": None if unclear else response,
        # When, not just which model: records written before 2026-10-23 have no
        # date at all, and "how old is this summary" had no answer.
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                         help=f"concurrent Ollama requests (default {DEFAULT_WORKERS}); "
                              f"benchmarked plateau is 2, this adds a small margin")
    parser.add_argument("--status", action="store_true",
                         help="print progress and exit -- no model calls")
    parser.add_argument("--redo", action="store_true",
                         help=f"also re-summarize documents whose newest summary is not from "
                              f"{MODEL} (or the notice rule); see scripts/run_summary_redo.sh")
    parser.add_argument("--hours", type=float, default=None,
                         help="stop cleanly after this many hours (checked between chunks)")
    parser.add_argument("--shard", type=parse_shard, default=None, metavar="I/N",
                         help="only process the I-th of N stable hash-partitioned "
                              "shards (0 <= I < N) -- for splitting the backlog "
                              "across machines, see module docstring")
    args = parser.parse_args()

    # Held for the whole run, --status included: load_checkpoint() truncates a
    # torn tail, which must never happen while another run is appending to it.
    with ocr_io.lock_or_exit():
        code = run(args)
    sys.exit(code)


def run(args):
    sources = load_source_texts()
    latest = {}
    checkpoint = load_checkpoint(latest)
    if args.shard is not None:
        i, n = args.shard
        sources = {tok: v for tok, v in sources.items() if shard_of(tok, n) == i}
    todo = [tok for tok in sources if tok not in checkpoint]
    retries = ocr_io.retry_tokens(sources, checkpoint, failed)
    todo += retries
    redo = []
    if args.redo:
        # A redo that errored is retried by retry_tokens above, up to its attempts;
        # one past them is left on the old model rather than asked forever.
        queued = set(todo)
        redo = [tok for tok in sources
                if tok in latest and tok not in queued
                and latest[tok].get("model") not in (MODEL, NOTICE_RULE)
                and not (failed(checkpoint[tok])
                         and ocr_io.attempts(checkpoint[tok]) >= ocr_io.MAX_ATTEMPTS)]
        todo += redo

    if args.status:
        shard_note = f" (shard {args.shard[0]}/{args.shard[1]})" if args.shard else ""
        new = len(todo) - len(retries) - len(redo)
        print(f"TOTAL_OCR_TEXT={len(sources):,} documents{shard_note}")
        print(f"DONE={len(sources) - new:,}  REMAINING={new:,}  RETRY={len(retries):,}"
              + (f"  REDO={len(redo):,}" if args.redo else ""))
        if args.redo:
            # Said apart, so the figure is not read as that many model calls: on the Mac
            # on 23 Dec 2026, 21,265 of the first 105,937 were notices.
            by_rule = sum(1 for tok in redo if is_notice(sources[tok][1]))
            print(f"REDO_BY_RULE={by_rule:,}  REDO_BY_MODEL={len(redo) - by_rule:,}")
        return 0

    if todo and not ollama_available():
        print("ERROR: Ollama is not responding on localhost:11434. Start it with "
              f"`ollama serve` (and `ollama pull {MODEL}` if the "
              "model isn't pulled yet). Nothing was written.", file=sys.stderr)
        sys.exit(1)
    if todo and not model_pulled():
        print(f"ERROR: Ollama is running but does not have {MODEL}. Run `ollama pull {MODEL}`. "
              "Nothing was written.", file=sys.stderr)
        sys.exit(1)

    new = len(todo) - len(retries) - len(redo)
    print(f"{len(sources):,} documents have OCR text, {len(sources) - new:,} "
          f"already summarized, {new:,} remaining"
          + (f", {len(retries):,} that failed before tried again" if retries else "")
          + (f", {len(redo):,} to redo with {MODEL}" if redo else "")
          + f". Workers: {args.workers}.")
    deadline = time.time() + args.hours * 3600 if args.hours else None

    start = time.time()
    processed = 0
    done_toks = set()
    errors = 0
    unclear_count = 0

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for chunk_start in range(0, len(todo), CHECKPOINT_EVERY):
            if deadline is not None and time.time() >= deadline:
                print(f"\n{args.hours}h time limit reached -- stopping cleanly.")
                break
            chunk = todo[chunk_start: chunk_start + CHECKPOINT_EVERY]
            futures = [pool.submit(summarize_one, tok, sources[tok][0], sources[tok][1])
                       for tok in chunk]
            new_records = []
            for future in as_completed(futures):
                try:
                    rec = future.result()
                except Exception as e:
                    rec = {"error": f"worker crashed: {e}"[:200]}
                ocr_io.count_attempt(rec, checkpoint.get(rec.get("tok")), failed)
                if "error" in rec:
                    errors += 1
                elif rec.get("unclear"):
                    unclear_count += 1
                new_records.append(rec)
                if rec.get("tok"):
                    done_toks.add(rec["tok"])

            append_checkpoint(new_records)
            processed += len(new_records)

            elapsed = time.time() - start
            done_so_far = min(chunk_start + CHECKPOINT_EVERY, len(todo))
            rate = processed / elapsed if elapsed else 0
            print(f"  {done_so_far:,}/{len(todo):,}  errors={errors} unclear={unclear_count}  "
                  f"({rate:.2f}/s, {elapsed:.0f}s elapsed)")

    print(f"\nFinished: {processed:,} documents processed this run "
          f"({errors:,} errors, {unclear_count:,} marked unclear).")
    print(f"Cumulative total on disk: {len(set(checkpoint) | done_toks):,} documents.")

    # Exit 0 meant nothing: a night where Ollama answered every request with an
    # error looked exactly like a good one to launchd and to the wrapper.
    # "Unclear" is an answer, not a failure, so it does not count.
    code = ocr_io.failed_run_exit(errors, processed)
    if code:
        print(f"ERROR: {errors:,} of {processed:,} summaries this run failed (more than "
              f"half); exiting {code}.", file=sys.stderr)
    return code


if __name__ == "__main__":
    main()
