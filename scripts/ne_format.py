"""On-disk layout of the published payload, and the only place that knows it.

The page needs three things, and they have very different access patterns:

  * columns you filter and sort on -- every row, every keystroke
  * document numbers -- every row, but only for substring search and the ~38
    rows actually on screen
  * link tokens -- only for rows someone clicks or exports

The first two are packed into whole files the page loads up front; the third
is split into fixed-size blocks fetched on demand. Blocks rather than byte
ranges into one file, because ranged requests are unusable here: GitHub Pages
serves a range against the *compressed* representation when the client
advertises gzip, which browsers always do and `fetch()` cannot override. Ask
for bytes 100-115 and you get bytes 100-115 of a gzip stream, plus a
Content-Range denominator that is the compressed length. See
scripts/chunk_search_db.py in this repository's history (retired with the search
prototype in Aug 2026), which hit the same wall.

Layout, where n = row count and V = vendor count:

    meta.json        dictionaries, counts, digests -- see build_site.py
    cols.i32.bin     vendorIdx[n], begin[n], end[n]            (4 bytes each)
    cols.f64.bin     amount[n]                                 (8 bytes each)
    cols.u8.bin      status[n], entity[n], type[n], adnIdx[n],
                     viewPresent[n], docLen[n], docCount[n]    (1 byte each)
    descsrc.bin      descSource[n]                             (1 byte each)
    descdoc.bin      descDocument[n]                           (1 byte each)
    aisrc.bin        aiSource[n]                                (1 byte each)
    aidoc.bin        aiDocument[n]                              (1 byte each)
    docs.bin         document numbers, packed, no separators
    vendors.bin      len[V] as u8, then vendor names packed as UTF-8
    vtok.bin         units[V] as u8, then V tokens packed as raw bytes
    tok/NNNNN.bin    per block: DN bytes then view bytes, TOKEN_BYTES each
    xdoc/NNNNN.bin   per block: the document list for rows publishing several

Every section holds exactly n (or V) elements, so a section's offset is just
`n * itemsize * sectionIndex`. No header, no offset table, no padding, and
nothing to get wrong except the row count -- which meta.count states and the
reader checks against the file length. Grouping by item size is what makes
that work: a file of one item size needs no alignment padding, and a fetched
ArrayBuffer always starts aligned at offset 0.

descsrc.bin looks like a u8 column and is deliberately not one: it is a fact
about the descriptions, not about the rows, and descriptions can be attached
to a payload that is already built and live (build_site.py's
--descriptions-only). That path writes no byte of any resident column file, so
a column there would go stale -- descriptions present, every row reporting it
has none, and nothing failing. Its own file lets whichever path writes the
descriptions write this alongside them, which is the only arrangement in which
the two cannot disagree.

docCount, by contrast, belongs in cols.u8.bin: it is a fact about the row,
comes from the scrape, and is only ever written by a full build.

aisrc.bin is the same idea as descsrc.bin, for a different kind of text: an
AI-generated summary (build_site.py's --ai-summaries-only), attachable the
same way and for the same reason. Its deferred block files live under ai/,
alongside desc/ and xdoc/, none of which this comment enumerates -- see the
note directly above write_desc_blocks and write_ai_blocks instead. aidoc.bin is
descdoc.bin's twin for the summaries: which of the record's documents each
summary was generated from. See AI_FORMAT_VERSION below.

Little-endian is assumed. Every browser this will run in is little-endian,
but meta records it and the page asserts it rather than rendering whatever
byte order it finds as dollar amounts.
"""

import array
import json
import os

FORMAT_VERSION = 2

# What each format version had in cols.u8.bin. Columns are only ever appended,
# so an older payload is a prefix of the current list and can still be read --
# which matters because build_site.py carries descriptions forward out of the
# previous build, and a version bump must not quietly drop 540,000 of them.
# Never renumber and never insert; add to the end and bump the version.
#
#   1  status, entity, type, adnIdx, viewPresent, docLen
#   2  ... and docCount

# Rows per token block. 2048 rows is 64 KiB of tokens -- one fetch per click,
# fast enough not to be felt, while keeping the file count in the hundreds.
BLOCK_ROWS = 2048

# Decoded length of a DN or view token. Measured across all 738,195 rows: every
# view token and all but three DN tokens decode to exactly this. The three
# exceptions travel in meta.dnExceptions rather than widening every record.
TOKEN_BYTES = 16

META = "meta.json"
COLS_I32 = "cols.i32.bin"
COLS_F64 = "cols.f64.bin"
COLS_U8 = "cols.u8.bin"
DOCS = "docs.bin"
VENDORS = "vendors.bin"
VTOK = "vtok.bin"
SELFTEST = "selftest.json"
TOK_DIR = "tok"
DESC_DIR = "desc"
XDOC_DIR = "xdoc"
DESC_SRC = "descsrc.bin"
DESC_DOC = "descdoc.bin"
AI_DIR = "ai"
AI_SRC = "aisrc.bin"
AI_DOC = "aidoc.bin"
WORDS = "words.bin"
POSTINGS = "postings.bin"
# The same index, over the AI summaries rather than the state's own words.
# Its own pair of files, not more words in the first: the page has to say which
# matches came from a model, and a word list shared by both could not tell it.
AI_WORDS = "aiwords.bin"
AI_POSTINGS = "aipostings.bin"
VGROUP = "vgroup.bin"

# What the page loads before it can render anything, in the order it needs them.
RESIDENT = (COLS_I32, COLS_F64, COLS_U8, DOCS, VENDORS)

# Section order within each column file. The names are the keys used by
# write_payload/read_payload, and the order here IS the on-disk order.
I32_COLUMNS = ("vendorIdx", "begin", "end")
F64_COLUMNS = ("amount",)
U8_COLUMNS = ("status", "entity", "type", "adnIdx", "viewPresent", "docLen", "docCount")
U8_COLUMNS_BY_VERSION = {1: U8_COLUMNS[:6], 2: U8_COLUMNS}

# docCount's reserved value for "nobody has asked this row yet".
#
# 0 means the state publishes no document, 1..254 mean that many, and this
# means unknown. The distinction is not pedantry: the backfill that fills this
# column in takes ~33 hours and is meant to be run in sittings, so a build made
# between them has hundreds of thousands of rows nobody has looked at. Without
# a separate value they would read as "one document" -- a claim, made about
# rows we know nothing about, in a payload whose whole point is that its
# numbers can be trusted. meta.incomplete has already been wrong twice in
# exactly this direction; see README.md.
DOC_COUNT_UNKNOWN = 255

_TYPECODE = {4: "i", 8: "d", 1: "B"}


def block_path(outdir, block):
    return os.path.join(outdir, TOK_DIR, f"{block:05d}.bin")


def desc_path(outdir, block):
    return os.path.join(outdir, DESC_DIR, f"{block:05d}.bin")


def ai_path(outdir, block):
    return os.path.join(outdir, AI_DIR, f"{block:05d}.bin")


def block_count(n):
    return (n + BLOCK_ROWS - 1) // BLOCK_ROWS


def _write_columns(path, names, columns, itemsize, n):
    with open(path, "wb") as f:
        for name in names:
            col = columns[name]
            if len(col) != n:
                raise ValueError(f"column {name!r} has {len(col)} items, expected {n}")
            if col.itemsize != itemsize:
                raise ValueError(f"column {name!r} is {col.itemsize}-byte, expected {itemsize}")
            f.write(col.tobytes())


def _write_packed(path, lengths, blobs):
    """A u8 length per item, then every item's bytes back to back."""
    with open(path, "wb") as f:
        f.write(bytes(lengths))
        for b in blobs:
            f.write(b)


def write_payload(outdir, columns, docs, vendors, vtokens, meta):
    """Write every file the page loads. `columns` maps name -> array.array.

    Returns the meta actually written, which gains a `bytes` map this function
    fills in from the files on disk -- so meta.json is written last.
    """
    n = meta["count"]
    os.makedirs(os.path.join(outdir, TOK_DIR), exist_ok=True)

    _write_columns(os.path.join(outdir, COLS_I32), I32_COLUMNS, columns, 4, n)
    _write_columns(os.path.join(outdir, COLS_F64), F64_COLUMNS, columns, 8, n)
    _write_columns(os.path.join(outdir, COLS_U8), U8_COLUMNS, columns, 1, n)

    # docLen already carries each document number's length, so docs.bin is
    # nothing but the bytes.
    with open(os.path.join(outdir, DOCS), "wb") as f:
        for d in docs:
            f.write(d)

    _write_packed(os.path.join(outdir, VENDORS), [len(v) for v in vendors], vendors)
    # V tokens are 16, 32, 48 or 64 bytes, so store the length in units of
    # TOKEN_BYTES and a u8 still covers far more than occurs.
    _write_packed(os.path.join(outdir, VTOK), [len(v) // TOKEN_BYTES for v in vtokens], vtokens)

    # Decompressed size per file. The page cannot ask the network for these:
    # Pages gzips every one of them, so Content-Length is the compressed length
    # while the reader yields decompressed bytes. Stating them here is what lets
    # the loader show a progress bar that means something.
    meta = dict(meta)
    # Stamped by the writer rather than trusted from the caller, so the file
    # and the version claiming to describe it cannot disagree -- read_payload
    # picks its column list from this.
    meta["formatVersion"] = FORMAT_VERSION
    meta["bytes"] = {name: os.path.getsize(os.path.join(outdir, name))
                     for name in RESIDENT + (VTOK,)}

    write_meta(outdir, meta)
    return meta


def write_meta(outdir, meta):
    """meta.json, on its own.

    Separate because it is written twice on a full build. write_payload needs
    it early to record each resident file's decompressed size, but the search
    index and the vendor groups are built afterwards and add keys of their own.
    write_payload copies the dict it is given, so those additions reached disk
    only on the --descriptions-only path, which rewrites meta.json at the end.

    Every full build therefore published a payload with no `vendorGroups` and
    no `wordCount` -- the vendor grouping silently absent -- and it went
    unnoticed because the builds we inspected had all had --descriptions-only
    run over them afterwards, which put the keys back.
    """
    with open(os.path.join(outdir, META), "w", encoding="utf-8") as f:
        json.dump(meta, f, separators=(",", ":"), sort_keys=True)


def write_token_blocks(outdir, dn, view, n):
    """Blocks of BLOCK_ROWS rows: all DN bytes, then all view bytes.

    A row with no view token gets TOKEN_BYTES of zero. Nothing reads those --
    the resident viewPresent column is the authority on whether a view URL
    exists -- but zeroing keeps the stride fixed, which is the whole point.
    """
    # Creates its own directory. It used to depend on write_payload having made
    # it first, which worked only because of call order in build_site.py and
    # failed the moment anything wrote token blocks on their own.
    os.makedirs(os.path.join(outdir, TOK_DIR), exist_ok=True)
    blank = b"\x00" * TOKEN_BYTES
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        with open(block_path(outdir, b), "wb") as f:
            for i in range(lo, hi):
                f.write(dn[i][:TOKEN_BYTES] if dn[i] else blank)
            for i in range(lo, hi):
                f.write(view[i] if view[i] else blank)


# Descriptions the state itself wrote into each document (see
# scripts/extract_scope.py). They are 39 MB of text -- more than five times the
# whole resident payload -- so they can never be loaded up front, and they are
# deliberately kept out of every resident file: a page that has not been taught
# about them reads the build exactly as before, which is why FORMAT_VERSION
# does not move.
#
# Blocked on the same BLOCK_ROWS boundary as the tokens, so one row's block
# number is its block number everywhere. Each block is self-describing -- a u16
# length per row, then the packed UTF-8 -- so nothing resident has to say which
# rows have a description. Zero length means none, which is also what a row the
# state published no readable file for gets.
DESC_LENGTH = "H"  # u16; extract_scope caps a description far below 65535


def write_desc_blocks(outdir, descriptions, n):
    """Write one block per BLOCK_ROWS rows. `descriptions` maps row -> bytes."""
    os.makedirs(os.path.join(outdir, DESC_DIR), exist_ok=True)
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        chunk = [descriptions.get(i, b"") for i in range(lo, hi)]
        for text in chunk:
            if len(text) > 65535:
                raise ValueError(f"a description is {len(text)} bytes; the length is a u16")
        lengths = array.array(DESC_LENGTH, [len(text) for text in chunk])
        with open(desc_path(outdir, b), "wb") as f:
            f.write(lengths.tobytes())
            for text in chunk:
                f.write(text)


def write_desc_sources(outdir, sources, n):
    """Which parser produced each row's description. `sources` maps row -> code.

    One byte per row, no header: the row count is meta.count and the reader
    checks it against the file length, same as the column files. A row with no
    description is 0, which is also what a build made before this file existed
    reads as -- the page treats a missing descsrc.bin as "nothing is known
    about sources" rather than "no row has a description".

    Written next to the description blocks and by the same callers, so the two
    are always made together. See the note at the top of this file.
    """
    column = array.array("B", bytes(n))
    for row, code in sources.items():
        column[row] = code
    with open(os.path.join(outdir, DESC_SRC), "wb") as f:
        f.write(column.tobytes())


# descdoc.bin's reserved value for "no record of which document this was".
#
# Needed because 0 is not neutral: it is a claim that the record's first
# document is the source, and index.html prints "description read from this
# one" beside whichever document the byte names. A description carried forward
# from a build that never kept its source used to be written as 0, and the live
# site put that sentence beside the wrong document on 1,050 rows. The page
# lists at most six documents and marks the one whose index equals this byte,
# so 255 marks none -- which is also the honest reading of a position past 254,
# and why the clamp below lands there.
DESC_DOC_UNKNOWN = 255


def write_desc_documents(outdir, positions, n):
    """Which of a record's documents each description was read from.

    A position in the state's own list, so it indexes the same order the xdoc
    blocks ship. 0 for a row described by its first document and for a row with
    no description at all -- the page asks whether there *is* one before it
    reads this, so the two never have to be told apart here. DESC_DOC_UNKNOWN
    for a description nobody recorded the source document of.

    Its own file for the same reason as descsrc.bin: --descriptions-only writes
    descriptions onto a built payload without touching a resident column, and a
    column there would go stale saying every description came from the first
    document while the blocks beside it said otherwise.
    """
    column = array.array("B", bytes(n))
    for row, position in positions.items():
        column[row] = min(position, DESC_DOC_UNKNOWN)
    with open(os.path.join(outdir, DESC_DOC), "wb") as f:
        f.write(column.tobytes())


def read_desc_documents(outdir, n):
    path = os.path.join(outdir, DESC_DOC)
    if not os.path.exists(path):
        return None          # a payload built before this file existed
    data = open(path, "rb").read()
    if len(data) != n:
        raise ValueError(f"{DESC_DOC} is {len(data)} bytes, expected {n}")
    column = array.array("B")
    column.frombytes(data)
    return column


def read_desc_sources(outdir, n):
    """The source code per row, or None if this build predates the file."""
    path = os.path.join(outdir, DESC_SRC)
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    if len(data) != n:
        raise ValueError(f"{DESC_SRC} is {len(data)} bytes, expected {n}")
    column = array.array("B")
    column.frombytes(data)
    return column


# AI-generated summaries (see scripts/generate_ai_summaries.py). Same deferred
# block shape as descriptions, and for the same reason -- text nobody should
# have to download up front -- but a different kind of claim: this is not the
# state's own words, it is a local model's guess at what a document says, and
# every byte here ships behind a label the page controls, never silently.
#
# aisrc.bin follows descsrc.bin's own reasoning exactly: it is a fact about
# the summaries, attachable to a build that is already live
# (--ai-summaries-only), so it cannot live in cols.u8.bin without going stale
# the moment that path runs. 0 means no summary; nonzero indexes into
# meta.aiModels, the same append-only, position-is-meaning scheme descsrc.bin
# uses for meta.descSources.
def write_ai_blocks(outdir, summaries, n):
    """Write one block per BLOCK_ROWS rows. `summaries` maps row -> bytes."""
    os.makedirs(os.path.join(outdir, AI_DIR), exist_ok=True)
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        chunk = [summaries.get(i, b"") for i in range(lo, hi)]
        for text in chunk:
            if len(text) > 65535:
                raise ValueError(f"an AI summary is {len(text)} bytes; the length is a u16")
        lengths = array.array(DESC_LENGTH, [len(text) for text in chunk])
        with open(ai_path(outdir, b), "wb") as f:
            f.write(lengths.tobytes())
            for text in chunk:
                f.write(text)


# What each AI-summary format version carries, recorded as meta.aiFormatVersion.
# Versioned apart from FORMAT_VERSION on purpose: --ai-summaries-only attaches
# summaries to a build that is already live, and must never touch a resident
# file -- so it cannot move the resident format either. Same rule as the
# columns above: never renumber, add to the end and bump.
#
#   1  ai/NNNNN.bin and aisrc.bin. Every summary is of the row's own document
#      (its View URL); no meta.aiFormatVersion at all means this.
#   2  ... and aidoc.bin: which of the record's documents was summarized, as a
#      position in the state's list (the xdoc order). A record whose own
#      document has no summary can now show one of another of its documents,
#      so the page has to be told which, and say so.
AI_FORMAT_VERSION = 2

# aidoc.bin's value for "not recorded". Same reasoning as DESC_DOC_UNKNOWN: 0 is
# a claim (the first document), so a position nobody knows must not be 0.
AI_DOC_UNKNOWN = 255


def write_ai_sources(outdir, sources, n):
    """Which model produced each row's summary. `sources` maps row -> code.

    Same shape and same reason as write_desc_sources: one byte per row, no
    header, 0 for a row with no summary -- including every row on a build made
    before this file existed, which is exactly how a missing aisrc.bin should
    read.
    """
    column = array.array("B", bytes(n))
    for row, code in sources.items():
        column[row] = code
    with open(os.path.join(outdir, AI_SRC), "wb") as f:
        f.write(column.tobytes())


def read_ai_sources(outdir, n):
    """The model code per row, or None if this build predates the file."""
    path = os.path.join(outdir, AI_SRC)
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    if len(data) != n:
        raise ValueError(f"{AI_SRC} is {len(data)} bytes, expected {n}")
    column = array.array("B")
    column.frombytes(data)
    return column


def write_ai_documents(outdir, positions, n):
    """Which of a record's documents each AI summary was generated from.

    The exact counterpart of write_desc_documents: a position in the state's
    list (the order the xdoc blocks ship), 0 for a row whose summary is of its
    first document and for a row with no summary -- the page asks aisrc.bin
    whether there is one before it reads this. AI_DOC_UNKNOWN where the
    position is not known. Its own file for the same reason as aisrc.bin.
    """
    column = array.array("B", bytes(n))
    for row, position in positions.items():
        column[row] = min(position, AI_DOC_UNKNOWN)
    with open(os.path.join(outdir, AI_DOC), "wb") as f:
        f.write(column.tobytes())


def read_ai_documents(outdir, n):
    """The summarized document's position per row, or None on a v1 build."""
    path = os.path.join(outdir, AI_DOC)
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    if len(data) != n:
        raise ValueError(f"{AI_DOC} is {len(data)} bytes, expected {n}")
    column = array.array("B")
    column.frombytes(data)
    return column


# ---------------------------------------------------------------- documents
#
# The document list for rows that publish more than one. Same block layout as
# the descriptions above -- a u16 length per row, then the packed payload --
# and for the same reason: it is wanted only for rows a reader actually opens,
# and ranged requests are unusable on Pages, so deferred data is block files.
#
# Rows with one document store nothing here. Their document is already the
# row's view token, and ~90% of the corpus is such a row.
#
# Per document inside a row's payload:
#
#     TOKEN_BYTES   the ViewDocument token, raw bytes
#     u8 + bytes    the state's file name  ("DOC2061661286", or a UUID)
#     u8 + bytes    the state's size string ("2Mb", "923Kb")
#
# Name and size are the state's own values, kept verbatim so a reader can
# check our list against the source. Both are far below 255 bytes; a longer
# one is a page change worth failing the build over rather than truncating.

def xdoc_path(outdir, block):
    return os.path.join(outdir, XDOC_DIR, f"{block:05d}.bin")


def pack_documents(documents):
    """One row's document list as bytes. See the layout note above."""
    out = bytearray()
    for doc in documents:
        token = doc["token"]
        if len(token) != TOKEN_BYTES:
            raise ValueError(f"document token is {len(token)} bytes, expected {TOKEN_BYTES}")
        name = doc["name"].encode("utf-8")
        size = doc["size"].encode("utf-8")
        for field, value in (("name", name), ("size", size)):
            if len(value) > 255:
                raise ValueError(f"document {field} is {len(value)} bytes; the length is a u8")
        out += token + bytes([len(name)]) + name + bytes([len(size)]) + size
    return bytes(out)


def unpack_documents(blob):
    """The inverse, for the round-trip check and the tests."""
    documents = []
    at = 0
    while at < len(blob):
        token = blob[at:at + TOKEN_BYTES]
        at += TOKEN_BYTES
        name_len = blob[at]; at += 1
        name = blob[at:at + name_len].decode("utf-8"); at += name_len
        size_len = blob[at]; at += 1
        size = blob[at:at + size_len].decode("utf-8"); at += size_len
        documents.append({"token": token, "name": name, "size": size})
    return documents


def write_xdoc_blocks(outdir, packed, n):
    """One block per BLOCK_ROWS rows. `packed` maps row -> pack_documents bytes."""
    os.makedirs(os.path.join(outdir, XDOC_DIR), exist_ok=True)
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        chunk = [packed.get(i, b"") for i in range(lo, hi)]
        for blob in chunk:
            if len(blob) > 65535:
                raise ValueError(f"a row's document list is {len(blob)} bytes; "
                                 "the length is a u16")
        lengths = array.array(DESC_LENGTH, [len(blob) for blob in chunk])
        with open(xdoc_path(outdir, b), "wb") as f:
            f.write(lengths.tobytes())
            for blob in chunk:
                f.write(blob)


def read_xdoc_blocks(outdir, n):
    """Every row's packed document list, reassembled from the blocks."""
    out = [b""] * n
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        rows = hi - lo
        data = open(xdoc_path(outdir, b), "rb").read()
        header = rows * 2
        if len(data) < header:
            raise ValueError(f"document block {b}: {len(data)} bytes, header alone is {header}")
        lengths = array.array(DESC_LENGTH)
        lengths.frombytes(data[:header])
        pos = header
        for i, length in enumerate(lengths):
            out[lo + i] = data[pos:pos + length]
            pos += length
        if pos != len(data):
            raise ValueError(f"document block {b}: {len(data) - pos} bytes past the last row")
    return out


def read_desc_blocks(outdir, n):
    """Every row's description bytes, reassembled from the blocks."""
    out = [b""] * n
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        rows = hi - lo
        data = open(desc_path(outdir, b), "rb").read()
        header = rows * 2
        if len(data) < header:
            raise ValueError(f"description block {b}: {len(data)} bytes, header alone is {header}")
        lengths = array.array(DESC_LENGTH)
        lengths.frombytes(data[:header])
        pos = header
        for i, length in enumerate(lengths):
            out[lo + i] = data[pos:pos + length]
            pos += length
        if pos != len(data):
            raise ValueError(f"description block {b}: {len(data) - pos} bytes past the last row")
    return out


def read_ai_blocks(outdir, n):
    """Every row's AI-summary bytes, reassembled from the blocks."""
    out = [b""] * n
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        rows = hi - lo
        data = open(ai_path(outdir, b), "rb").read()
        header = rows * 2
        if len(data) < header:
            raise ValueError(f"AI summary block {b}: {len(data)} bytes, header alone is {header}")
        lengths = array.array(DESC_LENGTH)
        lengths.frombytes(data[:header])
        pos = header
        for i, length in enumerate(lengths):
            out[lo + i] = data[pos:pos + length]
            pos += length
        if pos != len(data):
            raise ValueError(f"AI summary block {b}: {len(data) - pos} bytes past the last row")
    return out


# The search index over those descriptions. It stores which rows contain a
# word, never the words of a row -- the text itself always comes from the
# blocks above, so nothing here can distort what a reader sees.
#
#   words.bin      every distinct word, sorted, newline-separated. Sorted so
#                  the page can binary-search it, and so a prefix query is a
#                  contiguous run rather than a scan of 267,000 entries.
#   postings.bin   per word, in the same order: the number of rows, then each
#                  row id as a delta from the one before it, varint-encoded.
#                  Deltas because sorted row ids differ by far less than they
#                  are worth, and varints because most of those deltas fit in
#                  one byte.
#
# There is deliberately no offset table. The page reads postings.bin once,
# start to finish, building whatever lookup it wants in memory -- an offset
# array would add 1 MB to the download to save work already being done.
def _varint(value):
    out = bytearray()
    while True:
        seven = value & 0x7F
        value >>= 7
        out.append(seven | (0x80 if value else 0))
        if not value:
            return bytes(out)


def write_index(outdir, postings, words_name=WORDS, postings_name=POSTINGS):
    """`postings` maps word -> sorted row ids. Written in sorted word order."""
    words = sorted(postings)
    with open(os.path.join(outdir, words_name), "wb") as f:
        f.write("\n".join(words).encode("utf-8"))
    with open(os.path.join(outdir, postings_name), "wb") as f:
        for word in words:
            rows = postings[word]
            blob = bytearray(_varint(len(rows)))
            previous = 0
            for row in rows:
                blob += _varint(row - previous)
                previous = row
            f.write(blob)
    return words


def read_index(outdir, words_name=WORDS, postings_name=POSTINGS):
    """word -> row ids, decoded from the two files alone."""
    with open(os.path.join(outdir, words_name), encoding="utf-8") as f:
        words = f.read().split("\n")
    blob = open(os.path.join(outdir, postings_name), "rb").read()

    at = 0

    def take():
        nonlocal at
        value = shift = 0
        while True:
            byte = blob[at]
            at += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7

    out = {}
    for word in words:
        rows, previous = [], 0
        for _ in range(take()):
            previous += take()
            rows.append(previous)
        out[word] = rows
    if at != len(blob):
        raise ValueError(f"{postings_name}: {len(blob) - at} bytes past the last word")
    return out


# Which reviewed company each vendor spelling belongs to: one Int32 per vendor,
# -1 for the great majority that belong to none. Per vendor rather than per row,
# so it is 240 KB for 59,875 vendors instead of 3 MB for 738,195 rows -- small
# enough to be resident, which it must be, because search consults it on every
# keystroke.
#
# It never renames anything. Rows display the string the state recorded; this
# only says which of them are the same company, for search and for a total the
# page labels as ours.
def write_vendor_groups(outdir, group_of_vendor):
    """`group_of_vendor` is one int per vendor: a group index, or -1."""
    column = array.array("i", group_of_vendor)
    with open(os.path.join(outdir, VGROUP), "wb") as f:
        f.write(column.tobytes())


def read_vendor_groups(outdir, vendor_count):
    path = os.path.join(outdir, VGROUP)
    expected = vendor_count * 4
    actual = os.path.getsize(path)
    if actual != expected:
        raise ValueError(f"{VGROUP}: {actual} bytes, expected {expected} "
                         f"({vendor_count} vendors x 4)")
    column = array.array("i")
    with open(path, "rb") as f:
        column.frombytes(f.read())
    return column


def _read_columns(path, names, itemsize, n):
    """Read back by computing each section's offset from the spec."""
    expected = n * itemsize * len(names)
    actual = os.path.getsize(path)
    if actual != expected:
        raise ValueError(f"{path}: {actual} bytes, expected {expected} "
                         f"({len(names)} sections x {n} x {itemsize})")
    out = {}
    with open(path, "rb") as f:
        for i, name in enumerate(names):
            f.seek(n * itemsize * i)
            col = array.array(_TYPECODE[itemsize])
            col.frombytes(f.read(n * itemsize))
            out[name] = col
    return out


def _read_packed(path, count, scale=1):
    with open(path, "rb") as f:
        lengths = list(f.read(count))
        if len(lengths) != count:
            raise ValueError(f"{path}: expected {count} lengths, got {len(lengths)}")
        blob = f.read()
    expected = sum(lengths) * scale
    if len(blob) != expected:
        raise ValueError(f"{path}: payload is {len(blob)} bytes, expected {expected}")
    out, pos = [], 0
    for ln in lengths:
        size = ln * scale
        out.append(blob[pos:pos + size])
        pos += size
    return out


def read_payload(outdir):
    """Decode everything written above, from the files alone.

    Deliberately written against the layout as documented rather than by
    reusing the writer's internals: this is the decoder that build_site.py's
    verification runs against, so it has to be able to disagree with the
    encoder.
    """
    with open(os.path.join(outdir, META), encoding="utf-8") as f:
        meta = json.load(f)
    n = meta["count"]
    v = meta["vendorCount"]

    columns = {}
    columns.update(_read_columns(os.path.join(outdir, COLS_I32), I32_COLUMNS, 4, n))
    columns.update(_read_columns(os.path.join(outdir, COLS_F64), F64_COLUMNS, 8, n))
    # Read the columns this payload was actually written with, not the ones
    # the current code knows about.
    version = meta.get("formatVersion", 1)
    u8_names = U8_COLUMNS_BY_VERSION.get(version)
    if u8_names is None:
        raise ValueError(f"payload format version {version} is newer than this reader "
                         f"knows about (up to {FORMAT_VERSION})")
    columns.update(_read_columns(os.path.join(outdir, COLS_U8), u8_names, 1, n))

    doc_len = columns["docLen"]
    blob = open(os.path.join(outdir, DOCS), "rb").read()
    if len(blob) != sum(doc_len):
        raise ValueError(f"{DOCS}: {len(blob)} bytes, expected {sum(doc_len)} from docLen")
    docs, pos = [], 0
    for ln in doc_len:
        docs.append(blob[pos:pos + ln])
        pos += ln

    vendors = _read_packed(os.path.join(outdir, VENDORS), v)
    vtokens = _read_packed(os.path.join(outdir, VTOK), v, scale=TOKEN_BYTES)

    return columns, docs, vendors, vtokens, meta


def read_token_blocks(outdir, n):
    """DN and view bytes per row, reassembled from the blocks."""
    dn = [None] * n
    view = [None] * n
    for b in range(block_count(n)):
        lo = b * BLOCK_ROWS
        hi = min(lo + BLOCK_ROWS, n)
        rows = hi - lo
        data = open(block_path(outdir, b), "rb").read()
        if len(data) != rows * TOKEN_BYTES * 2:
            raise ValueError(f"block {b}: {len(data)} bytes, expected {rows * TOKEN_BYTES * 2}")
        for i in range(rows):
            off = i * TOKEN_BYTES
            dn[lo + i] = data[off:off + TOKEN_BYTES]
            off = rows * TOKEN_BYTES + i * TOKEN_BYTES
            view[lo + i] = data[off:off + TOKEN_BYTES]
    return dn, view
