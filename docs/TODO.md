# Vinyl — a Parquet reader in Vx

## Purpose

Build a production-grade, fast and memory-efficient Parquet reader in Vx. Grow the
Vx language, compiler, runtime and standard library alongside it.

The two goals feed each other. The reader is the workload that shows what Vx is
missing. When Vx cannot express something well, fix it in Vx (or file the issue and
work around it in a way that is easy to remove later). Do not hide the gap in C.

"Production grade" means:

- It reads the files that real writers produce: dictionary encoding, Snappy and Zstd
  compression, nullable columns, strings, and data page V1 and V2.
- It never crashes on malformed or hostile input. Every bad file returns an error.
- It passes the `apache/parquet-testing` corpus for every feature it claims to
  support, and rejects the rest with a clear "not supported" error.
- It is competitive on speed. The target is to be within 1.5x of arrow-rs and
  pyarrow (arrow-cpp) on single-threaded decode, and to scale with threads.

## Working principles

- Keep the parser logic in Vx. Use foreign calls for system calls (`open`, `read`,
  `lseek`, `mmap`, `munmap`) and, for a bounded time, for Zstd. Every other foreign
  call needs a friction-log entry that says why.
- Fix gaps in Vx when the fix is small and clear. Otherwise file an issue, link it in
  the friction log, and use the smallest workaround.
- Search vx-lang/Vx before you file an issue. If one exists, add the parser's
  reproducer and use case as a comment.
- Pin the Vx revision in `vx-revision.txt`. Each friction-log entry names the
  revision that it was reproduced on.
- Build with `VX_FLAT_DBG=1` from time to time. Log each
  `declined ... using the AST path` line that comes from parser code. The AST code
  generator is an acceptable fallback, but a decline in a hot loop is a performance
  bug.
- Measure from Phase 3 onwards. Every phase after Phase 3 records its throughput
  against the baseline readers. A change that makes the reader slower needs a reason.
- Keep every phase independently testable with small, checked-in fixtures.
- Keep the docs small: one reproducer per friction-log row.
- Each phase ends with a "Done when" line. A phase is complete only when that line
  is true.

## Architecture (first draft)

These ideas come from Hardwood (`~/dev/hardwood`, see `ARCHITECTURE.md` and
`_designs/`). They are a starting point, not a commitment.

- **A hand-written Thrift compact protocol parser.** It reads only the fields the
  reader needs, skips unknown fields, and checks every length against the bytes
  that remain.
- **Columnar output first.** The main API returns typed column buffers plus a
  validity bitmap, in an Arrow-compatible layout: one values buffer per fixed-width
  column, and offsets plus data for `BYTE_ARRAY`. A row API, if needed, sits on top.
- **Separate flat and nested paths.** A schema with no repeated fields takes a fast
  path with no repetition levels. Nested schemas come later.
- **The page is the unit of work.** Metadata parsing produces a list of pages. The
  decode step turns one page into a slice of an output column. This makes
  parallel decode, and later GPU decode, a scheduling question.
- **Defensive limits.** Check every offset and length against the file before use.
  Limit a page's declared uncompressed size by the codec's maximum expansion ratio,
  and limit total allocation per read. Hardwood does both (see its
  `EXCEPTION_MODEL.md` and recent commits on page sizes).
- **One error type.** A `Result` whose error holds a kind, a byte offset, and the
  column and page when known. Use `?` for propagation.

Not taken from Hardwood for now: the row reader, the writer, S3, the JVM threading
model and the parquet-java compatibility layer.

## Phase 0 — Scaffold, fixtures and baselines

- [x] Pin the Vx revision in `vx-revision.txt`, and add a build script that uses it.
      (`scripts/build-vx.sh` builds it into `.vx/`; `scripts/vxc` runs it.)
- [x] Check the Vx features the plan depends on, on the pinned revision. Record each
      result in the friction log (`docs/FRICTION.md`, probes in `probes/`):
  - [x] Starting CPU threads, and sharing read-only data and a work queue between
        them. Works: `tasks` and `spawn` give OS threads, and 4 tasks scale 4x.
  - [x] `Result<T, ParseError>` where `ParseError` is a struct with an `Option`
        field (Vx#2901, open), on both code generators. Correct on both, but the
        flat code generator declines the program (F1). Use `i32` with -1 for now.
  - [x] `?` on that `Result` across several function levels. Works.
  - [x] `Vec<u8>` and `Vec<i64>` in a tight loop. `Vec` methods are 4x to 7x slower
        than raw pointer writes (F2). `Vec` has `i32` lengths and no `reserve` or
        `set_len` (F3).
- [ ] Write a fixture generator with a pinned pyarrow version and explicit writer
      settings. Cover: plain and dictionary encoding, no compression, Snappy and
      Zstd, data page V1 and V2, required and nullable columns, every primitive type,
      and `BYTE_ARRAY`.
- [ ] Generate malformed and truncated counterparts of the small fixtures.
- [ ] Add `apache/parquet-testing` as a pinned checkout or submodule. Write a manifest
      that marks each file as expected to pass, or expected to return
      "not supported" with a named reason.
- [ ] Write a reference dumper (pyarrow) that prints each fixture's schema and values
      in a stable text format. The Vx reader prints the same format, and tests compare
      the two.
- [ ] Set up the benchmark harness: a few large files (for example a TPC-H
      `lineitem` and an NYC taxi month), and scripts that time pyarrow and arrow-rs on
      the same files and columns. Record the baseline numbers once.
- [ ] Create the friction log with these columns: symptom, minimal reproducer,
      expected Vx behavior, actual behavior, Vx revision, linked Vx issue, and
      suggested change.
- [ ] Add the first friction-log entries:
  - `std::fs::File::open` returns a `File`, not a `Result`. `read` returns 0 for end
    of file, read errors and null buffers alike.
  - The doc comment on `File::open` says a failed open cannot be detected because of
    Vx#714. Vx#714 is closed, and `core::ptr::is_null` exists. Fix the comment, and
    consider making `open` return a `Result`.
  - There is no slice type for a byte buffer. Comment on Vx#534 (`&[T]`) with the
    byte-reader use case.
  - `std::mmap::mmap` returns `MAP_FAILED` (-1). The qwen app checks for it with its
    own helper (`map_failed` in `apps/qwen/src/weights.vx`). Propose a shared helper
    in `std::mmap`.

Done when: the generator rebuilds every fixture, each fixture has a reference
output, the baseline numbers are recorded, and the friction log has its first
entries with issue links.

## Phase 1 — File and byte substrate

- [ ] Open and memory-map a file through `open`, `lseek` and `mmap`, and return a
      `Result`. `apps/qwen/src/weights.vx` shows the pattern; replace its `assert`
      calls with errors.
- [ ] Give the mapping an owning type that unmaps on drop. Log what Vx cannot check
      about views that outlive it.
- [ ] Keep a plain `read` path too, for files that cannot be mapped (pipes, and later
      remote storage). Hide both behind one input interface.
- [ ] Define a bounded byte reader: pointer, length and position, with checked
      little-endian reads, ULEB128 and zigzag varints, and checked sub-ranges. Use
      contracts on each read. Replace it with a slice when Vx#534 lands.
- [ ] Define the error type and the error kinds.
- [ ] Parse and validate the magic bytes and the footer length. Reject the encrypted
      footer magic (`PARE`) with "not supported".
- [ ] Test every out-of-bounds and truncated-read boundary.
- [ ] Add a mutation test: truncate bytes, flip bits and edit length fields in the
      valid fixtures. Check that the reader returns an error and never crashes.

Done when: every valid fixture passes the magic and footer checks, every malformed
fixture returns the expected error kind, and the mutation test finds no crash.

## Phase 2 — Metadata and page discovery

- [ ] Implement the Thrift compact protocol reader: field headers, varints, binary,
      lists, structs, and skipping of unknown fields. Limit nesting depth and list
      lengths.
- [ ] Parse `FileMetaData`: schema, row groups, column chunks and key-value
      metadata.
- [ ] Build the schema tree, with physical and logical types, and repetition. Compute
      the maximum definition and repetition level for each leaf column.
- [ ] Parse page headers (data page V1 and V2, and dictionary page) for one column
      chunk.
- [ ] Validate every offset and length against the file before use.
- [ ] Produce a page-work list: for each column chunk, its dictionary page and data
      pages with their offsets, sizes, value counts and codec.
- [ ] Add a small command-line tool that prints the schema, row groups and pages.
      Compare its output with pyarrow's metadata for every fixture.
- [ ] Run the mutation test on the metadata bytes.
- [ ] Note how natural recursive and optional structures and `Vec` are in Vx.

Done when: the reader produces the page-work list for every valid fixture and every
`parquet-testing` file in the manifest, and every malformed-metadata fixture
returns an error before any out-of-range read.

## Phase 3 — CPU decode for flat columns

Order: get one path right and fast, then widen.

- [ ] Plain decode of `INT32`, then `INT64`, `FLOAT`, `DOUBLE` and `BOOLEAN`, into
      a typed column buffer.
- [ ] The RLE/bit-packed hybrid decoder. Make it fast: unpack whole groups of 8
      values, with a separate routine for each bit width.
- [ ] Definition levels for nullable flat columns, and the validity bitmap.
- [ ] Dictionary pages and `RLE_DICTIONARY` indices, with a bounds check on every
      index.
- [ ] Data page V2 (levels stored outside the compressed section).
- [ ] Concatenate pages and row groups into one output column. Allow batch-by-batch
      reads with a fixed row count.
- [ ] Projection: read only the columns that the caller asks for.
- [ ] Measure single-threaded throughput against the baselines. Profile allocations
      and copies. Check that bounds checks do not stay in the inner loops.

Done when: every flat uncompressed fixture matches its reference output, and the
throughput numbers are recorded against the baselines.

## Phase 4 — Compression

- [ ] Snappy, written in Vx. It is small and a good test of byte-level code. Compare
      speed with the C library.
- [ ] Zstd through FFI to `libzstd`, behind a small codec interface. Record why it is
      foreign in the friction log. A Vx implementation is a later, optional goal.
- [ ] GZIP and LZ4_RAW: decide whether to support them now or return
      "not supported".
- [ ] Limit the declared uncompressed size by the codec's maximum expansion ratio.
- [ ] Reuse decompression buffers across pages.

Done when: every compressed flat fixture matches its reference output, and the
compressed `parquet-testing` files in the manifest pass.

## Phase 5 — Strings and logical types

- [ ] `BYTE_ARRAY` plain and dictionary decode into offsets plus a data buffer.
- [ ] `FIXED_LEN_BYTE_ARRAY`.
- [ ] `DELTA_BINARY_PACKED`, `DELTA_LENGTH_BYTE_ARRAY`, `DELTA_BYTE_ARRAY` and
      `BYTE_STREAM_SPLIT`.
- [ ] Logical types needed for correct output: strings, dates, timestamps (with unit
      and UTC flag), decimals. Deprecated `INT96` timestamps.
- [ ] Optional: check that strings are valid UTF-8.

Done when: every flat fixture and every flat `parquet-testing` file in the manifest
passes.

## Phase 6 — Parallel decode

- [ ] Decode the pages of different columns and row groups on a pool of CPU threads.
- [ ] Decode the pages of one column in parallel when the output positions are known
      ahead of time.
- [ ] Limit the memory in flight. Apply back-pressure when the consumer is slower
      than the decode.
- [ ] Measure scaling from 1 to N threads against the baselines.
- [ ] Record what Vx's threading, atomics and channels make easy or hard.

Done when: multi-threaded reads match single-threaded results on every fixture, and
the scaling curve is recorded.

## Phase 7 — Nested schemas

- [ ] Repetition levels, and the conversion from levels to list offsets and struct
      validity (Dremel assembly).
- [ ] `LIST` and `MAP` logical types, including the legacy two-level list layouts.
- [ ] Hardwood's `_designs/NESTED_DECODE.md` is the reference for this.

Done when: every nested fixture and every nested `parquet-testing` file in the
manifest passes.

## Phase 8 — Selective reads

- [ ] Row-group pruning by column statistics.
- [ ] The column index and offset index (page index), and page pruning.
- [ ] Simple predicates on the decoded data. Evaluate predicates on dictionary
      entries once, not on every row.
- [ ] Bloom filters (optional).

## Phase 9 — GPU decode

This phase is an accelerator for a reader that already works. It is not the main
path.

- [ ] Name the GPU target. The development machine has an Apple GPU and no NVIDIA
      card. Check what the Metal backend rejects today (f64, atomics, vector
      operations) on the pinned revision. NVIDIA code can only be compiled, not
      run, without access to an NVIDIA machine.
- [ ] Keep file I/O, metadata and page scheduling on the CPU.
- [ ] Decode plain fixed-width pages and bit-unpack dictionary indices on the GPU.
      Keep the decoded column in GPU memory.
- [ ] Measure transfer, allocation, kernel and total time separately. Compare with
      the CPU path.
- [ ] Add a GPU-side consumer (filter or aggregate) so the result is not copied back
      only to be measured.
- [ ] Record whether irregular kernels, dynamic launch sizes and device-side byte
      access are expressible in Vx.

Done when: the GPU decode matches the CPU result on the named target, and each
stage time is recorded.

## Out of scope for now

- Writing Parquet files.
- Encrypted files.
- Remote storage (S3).
- LZO and Brotli.

## Completion artifacts

- [ ] A supported-features matrix and a list of non-goals.
- [ ] The `parquet-testing` manifest, with a pass or "not supported" result for each
      file.
- [ ] A benchmark report against pyarrow and arrow-rs. It separates I/O, metadata,
      decompression, decode and total time, for one thread and for N threads.
- [ ] A list of Vx issues, each linked to a minimal reproducer or regression test.
      Build it from the friction log.
- [ ] A short retrospective: which Vx features made the reader clearer or faster, and
      which gaps mattered most.
