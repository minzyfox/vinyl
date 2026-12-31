# Vinyl — implementation plan

## Purpose

Build the fastest practical Parquet reader across full scans, selective reads,
small files, and CPU and GPU workloads, and add writing after it. Vx is evolving fast. Build the language,
compiler, runtime, and standard library alongside Vinyl as the workload exposes
missing features and performance problems.

[ARCHITECTURE.md](ARCHITECTURE.md) defines the goals, component boundaries, user
APIs, and CPU/Apple GPU contract. This document holds the plan of implementation work.
Hardwood, Polars, and cuDF provide complementary references, as described there.

Production readiness also requires real-writer compatibility, bounded memory,
clear errors for malformed or unsupported input, and corpus coverage for every
claimed feature. Benchmark results must name the hardware and supported scope.

## Where the status is

Each open item is a GitHub issue, and each milestone (and the backlog, and the completion
artifacts) has a tracking issue whose sub-issues are its items. Each milestone is also a GitHub
milestone. The issue is the record of the status: open, in progress (an open PR names it) or
closed. This file is the record of the design and the evidence. When an item is done, the PR
that does it replaces the item's issue link here with `Done:` and a note of the evidence, and
closes the issue with `Fixes #N`. A PR that does part of an item says `Part of #N`, and the
issue stays open. Items marked `Done:` without an issue were done before the issues existed
(2026-12-09). A new item gets its issue first, as a sub-issue of its section's tracking issue,
and then its line here. Each open entry of [FRICTION.md](FRICTION.md) has an issue with the
label `friction`, under [#109][109].

## Working principles

- Keep parsing and compute logic in Vx. Use foreign calls for system operations
  and, temporarily, Zstd. Record other foreign calls in the friction log.
- Fix small, clear Vx gaps. Otherwise link an issue and use a removable workaround.
  Search existing Vx issues before filing another one.
- Pin the compiler in `vx-revision.txt`. Record reproductions against that revision.
  Recheck affected probes whenever the pin changes.
- Check CPU code with `VX_FLAT_DBG=1`. Record parser fallbacks to the AST code
  generator, especially in hot loops. Verify GPU execution on actual Apple hardware.
- Measure from the first end-to-end scan. Record throughput, latency, and memory
  for each later milestone. Explain regressions.
- Keep small, reproducible fixtures and reference outputs. Add malformed inputs
  and mutation coverage as each feature lands.
- Track support separately for CPU and GPU. Forced GPU execution must report
  unsupported features rather than silently decode on CPU.
- Every limited starting scope must name its future expansion and a tracked
  follow-up below. Completing the initial scope does not complete that follow-up.
- A milestone is complete only when its “Done when” conditions hold.

## Preparation — scaffold, fixtures and feasibility

The completed probes below describe the pinned revision, not current Vx generally.

- Done: Pin the Vx revision in `vx-revision.txt`, and add a build script that uses it.
      (`scripts/vxc` runs it from the shared `~/dev/vx-snapshot` build when that has the same
      revision, or from `.vx/`, which `scripts/build-vx.sh` builds.)
- Done: Check the Vx features the plan depends on, on the pinned revision. Record each
      result in the friction log (`docs/FRICTION.md`, probes in `probes/`):
  - Done: Starting CPU threads, and sharing read-only data and a work queue between
        them. Works: `tasks` and `spawn` give OS threads, and 4 tasks scale 4x.
  - Done: `Result<T, ParseError>` where `ParseError` is a struct with an `Option`
        field, on both code generators. Fixed on the pinned revision by [Vx#3143](https://github.com/vx-lang/Vx/issues/3143):
        the probe stays on the flat path (F1). Use `Option<i32>` directly.
  - Done: `?` on that `Result` across several function levels. Works.
  - Done: `Vec<u8>` and `Vec<i64>` in a tight loop. `get` and `set` cost the same as a
        raw pointer since [Vx PR #3841](https://github.com/vx-lang/Vx/issues/3841) (F2, fixed at `c1c1398dd8ad`). `Vec` has `i32`
        lengths; `zeroed`, `extend_from_raw` and, since `76d91b803741`, `reserve` and
        `set_len` cover one-step sizing and bulk copies (F3).
- Done: Create the friction log with revision, reproducer, expected and actual
      behavior, issue link, and suggested change (`FRICTION.md`, F1–F5).
- Done: Probe the first milestone's Apple GPU operations on the pinned compiler:
      byte access, integer and float decoding, comparison, row selection, and
      device batch consumption. `scripts/probe-apple-gpu.sh` checks actual Metal
      dispatch on the M4 Pro, both code generators, and CPU fallback. See F6 for
      the subnormal comparison gap and the shared bit-based comparison workaround.
- Done: Generalize and test bit-based FLOAT comparisons for arbitrary filter constants.
      `src/values/float_compare.vx` implements all six IEEE predicates. The GPU runner checks
      2,320 pairs against an independent Python oracle on CPU and Metal, with both
      code generators and flat `-O3`. Scan probes use the helper for `> 20` and `> 0`.
      Native Metal comparisons still flush subnormal inputs (F6); use the helper
      on encoded bits when implementing actual reader filters.
- Done: Create a fixture generator with pinned pyarrow and explicit writer settings.
      Start with required `INT32` and `FLOAT`, plain encoding, uncompressed V1,
      multiple pages, and multiple row groups. Include empty files and edge values.
      `scripts/generate-parquet-fixtures.py` pins pyarrow 26.0.1. Four generated
      fixtures, exact-bit references, hashes and verified page layouts are in
      `fixtures/generated/`; reproduction commands are in `fixtures/README.md`.
      Expand the generator, reference dumper, and corpus manifest with milestones 2–6.
- Done: Generate malformed, truncated, and valid-but-unsupported fixtures.
      `fixtures/generated/cases.manifest.json` records 10 malformed cases and
      9 valid cases outside milestone 1, with expected categories/reasons, hashes,
      provenance and pyarrow validation. These are future-reader expectations;
      run them against Vinyl once file input and metadata parsing exist.
- Done: Write a stable reference dumper for schemas and projected/filtered values.
      `scripts/dump-parquet-reference.py` records required physical schemas, row IDs,
      projections and exact FLOAT bits. Initial numeric `>` filters use independent
      Python value comparisons; expand it with later reader features.
- Done: Pin `apache/parquet-testing` and create a support manifest. Classify files
      as supported, unsupported with a named reason, or malformed with an error.
      `fixtures/parquet-testing/revision.txt` pins `0e00127a431f`;
      `manifest.json` inventories 257 Parquet files (1 expected supported,
      221 unsupported, 35 malformed) and 234 auxiliary files. Classifications
      are milestone-1 expectations, not Vinyl execution results. Reproduce with
      `scripts/fetch-parquet-testing.sh` and `scripts/inventory-parquet-testing.py`.
- Done: Investigate and log file-input gaps: `File::open` and read-error reporting,
      the stale [Vx#714](https://github.com/vx-lang/Vx/issues/714) comment, byte slices ([Vx#534](https://github.com/vx-lang/Vx/issues/534)), and a shared `MAP_FAILED` helper.
      F7–F10 record remaining API gaps and workarounds. `scripts/probe-file-input.sh`
      verifies raw read statuses, null checks, and mmap success/failure on both
      generators and with `-O3`; it reproduces the slice gap. Since Vx `06d0dc17338b`
      ([Vx#3547](https://github.com/vx-lang/Vx/issues/3547)) the duplicate-extern gap is fixed and the probe checks `std::mmap`'s
      `mapping_failed` (F9 and F10, both fixed).
      [Vx#714](https://github.com/vx-lang/Vx/issues/714) is closed; the comments are stale. Since Vx `76d68d306ed4`, use the
      safe `File::open` and `File::read` (F7, checked by `probes/file_input/safe_api.vx`)
      and explicit mapping-failure checks when implementing local input. Since Vx
      `f6870935d3d7`, `File::map` maps a whole file with a `Result` and unmaps it on drop
      (F9), so whole-file input needs no raw `mmap`.

Done when: the initial fixtures and references are reproducible, file-input gaps
are recorded, and the pinned Vx compiler can express the required CPU and Metal work.

## Milestone 1 — one useful scan on CPU and Apple GPU

Tracking issue: [#40][40].

Scope: local files, flat required `INT32` and `FLOAT`, plain encoding,
uncompressed data page V1, multiple pages and row groups, projection, and one
numeric comparison filter. Both engines decode values and evaluate the filter.
Nullable data, dictionaries, compression, strings, and nested data follow later.
The [expansion map](#expansion-map) tracks each initial restriction and its follow-up.

### Input and metadata

- Done: Implement owning local-file input with checked range access and a read path.
      Return errors and release resources reliably. `src/file/input.vx` defines
      `LocalFile`, opened with `open_local(&Files, &String)` or `open_in_folder`. It
      owns the `File`, so the file closes on every path. `read_range(offset, len)`
      returns a `Vec<u8>` of exactly `len` bytes for a `ByteReader`. Ranges outside the
      file are `Truncated` without overflow, and open, seek and read failures are `Io`.
      One range is shorter than 2^31 bytes (F3). `tests/vx/local_file.vx` passes on
      both code generators and at `-O3`. The short-read path (a read that fills only
      part of the range, finished through a scratch buffer) has no test: regular files
      do not produce short reads, and pipes, which do, cannot seek.
- Done: Map large files where suitable, behind the same `read_range` interface. Mapping
      needed the raw `MAP_FAILED` check (F9) and only `std::fs`'s `mmap` (F10). Measure
      it against `read_range` on a large scan before adopting it.
      `LocalFile::map` uses `File::map` (F9), so neither raw `mmap` nor its check is needed.
      `collect` maps the file once and reads every chunk from the mapping; the footer still
      uses `read_range`. `benchmarks/input_speed.vx` measured 12 to 13 ms against 15 to 17 ms
      for a 64 MiB chunk from the page cache ([ENGINES.md](ENGINES.md#layer-1-the-work-list)).
      Disk reads, a file larger than memory, and a file that shrinks while mapped (SIGBUS) are
      not measured or handled.
- Done: Define a bounded byte reader and one parse-error type with kind, byte offset,
      and column/page context when known. Use explicit checks for untrusted data.
      `src/error.vx` defines `ParseError` with a kind, file offset, optional column
      and page, and a fixed reason. `src/file/bytes.vx` defines `ByteReader` over a
      pointer and length (F8), with overflow-safe range checks and file offsets.
      `tests/vx/byte_reader.vx` passes on both code generators and at `-O3`.
      Run Vx tests with `scripts/test-vx.sh`.
- Done: Validate magic and footer length. Reject encrypted footers clearly.
      `src/file/footer.vx`: `read_footer(&mut LocalFile)` checks the closing magic first
      (`PARE` is `Encrypted`), then the opening magic, then that the metadata length
      fits between them, and reads the metadata into a `Footer` with a `ByteReader`.
      Empty or damaged metadata passes here and fails in the Thrift parser.
      `tests/vx/footer.vx` covers every generated fixture, plus in-memory `PARE` files
      and the exact length bounds. `truncated_trailer` now expects `invalid_magic`:
      the bytes alone cannot tell it from a corrupted closing magic.
- Done: Implement the required Thrift compact protocol parsing and unknown-field
      skipping. Bound lengths, offsets, allocation sizes, and nesting depth.
      Design: [THRIFT.md](THRIFT.md). `src/file/thrift.vx` implements it with every rule tested
      (hand-written and Apache Thrift vectors, the parquet-testing corpus, truncation and
      mutation). Its skip runs at 490 MB/s on a 7.1 MB footer
      ([measurements](THRIFT.md#measurements)).
  - Done: Move the protocol layer's reads to a sticky error: the reader keeps the first
        `ParseError`, moves to the end of its input, and returns 0 from every later read, so
        sizes are 0 and loops stop. Struct decoders check the flag once per struct and before
        returning `Ok`, so a forgotten check cannot produce a wrong successful result. Keep
        `Result` at struct boundaries. Why: a `Result<_, ParseError>` on every non-inlined
        read costs about 11x a plain return in Vx, where Rust pays nothing extra for a large
        error ([F13](FRICTION.md#f13-fixed-a-result-with-a-large-error-type-was-slow-when-the-call-was-not-inlined));
        a scratch sticky skip took 10 ms instead of 130 ms. Done when the existing tests pass
        unchanged in what they check, and the wide-footer skip is remeasured and recorded.
        Done: every test passes with the same checks and the same mutation outcomes, and the
        skip takes 14.4 ms, down from 130 ms (`_status` byte reads remove the remaining
        `Result`s on the hot path).
- Done: Parse schema, row groups, column chunks, and V1 page descriptions on the CPU.
      Reject unsupported types, encodings, and codecs with named reasons.
      `src/file/metadata.vx` decodes the structs in [THRIFT.md](THRIFT.md#the-structs-milestone-1-reads)
      (the wide footer in 19.5 ms, eagerly; lazy row groups were measured and not taken), and
      `src/file/support.vx` refuses the rest ([what milestone 1 reads](THRIFT.md#what-milestone-1-reads)).
- Done: Compare metadata with reference output. Exercise truncated reads and mutated
      metadata before allowing either engine to access page data.
      `tests/vx/metadata_reference.vx` compares every decoded field and page header of 13
      fixtures with Apache Thrift's decode, checked against pyarrow; the corpus walk compares
      211 footers by digest; `tests/vx/metadata_footers.vx` cuts and mutates 8 footers. A scan
      must run `check_file` and `check_page` before it reads page data.
- [#49][49] Accept an empty list header with element type 0. fastparquet writes an empty optional
      list (an empty `key_value_metadata`, for example) as the single byte `0x00`. That is a
      count of 0 with element type 0, and `CompactReader::list_header` in `src/file/thrift.vx`
      refuses it as `Malformed` (`is_value_kind` accepts 1 to 12). Polars accepts element
      type 0 when the count is 0 ([polars.md](references/polars.md#9-quirks-of-real-world-files)).
      Keep refusing type 0 when the count is nonzero. Done when a fixture written by pinned
      fastparquet with an empty optional list decodes, a hand-written `0x00` list header passes
      and `0x10` still fails, and the corpus walk and mutation tests still pass.

### Test harness

The suites are `scripts/test-vx.sh` (16 files, each flat, AST and `-O3`),
`scripts/test-thrift-corpus.sh` (needs the fetched corpus), the Python fixture and corpus
tests (pinned pyarrow), and the GPU and file-input probes. `scripts/test-all.sh` also checks
that the generated `tests/vx/collect_reference.vx` is up to date.

- Done: Add `scripts/test-all.sh` that runs the Vx tests, the corpus walk (fetching the
      pinned corpus if absent) and the Python tests, and fails if any fails. Give it and
      `test-vx.sh` a fast flat-only mode for edits; keep all three modes before a PR.
      `--fast` selects the flat code generator in both. The Python tests use
      `$VINYL_PYTHON` (a Python with pyarrow 26.0.1), or `uv` when it is unset; with neither,
      the run fails rather than skipping them. The GPU and file-input probes stay separate.
- Done: Add end-to-end tests that compare projected and filtered output with the
      `scripts/dump-parquet-reference.py` references, exact FLOAT bits included, for every
      initial-scope fixture. `tests/vx/collect_reference.vx`, generated from the references by
      `scripts/generate-collect-reference.py`, collects all 20 reference queries on the CPU and
      compares the row count, the columns and their order, and every value. The GPU runs the
      same cases under "Acceptance and measurements".
- [#50][50] Turn the Apple GPU probe into regression tests once an `apple_gpu` engine path
      exists. Each test must confirm Metal dispatch, not only matching values.
- [#51][51] Decide whether to run the suites in CI. Metal tests need Apple hardware.
- Done: a GitHub Pages site at https://minzyfox.github.io/vinyl/ ([#147][147]). As Hardwood's
      site is, it is the docs: an mdBook 0.5.4 of the committed `docs/` (`book.toml`,
      `docs/SUMMARY.md`), whose first page says what Vinyl reads, with the README's engine
      table and build steps included rather than copied. `scripts/book-links.py` turns links
      to files outside the book into GitHub links and fails the build on a missing target;
      `.github/workflows/pages.yml` builds it, checks every page, file and heading link with
      lychee, and deploys from `main`.

### Scan API and planning

- Done: Implement `parquet.scan`, `select`, and `filter` without eager value decoding.
      `src/scan.vx`: `scan(&Files, &String)` opens the file, reads the footer and decodes the
      metadata. No column chunk is read. `select` and `filter` record the request, and `plan`
      checks it. The struct is `Scan`. It was `ParquetScan` until Vx `8b955de6`, because Vx's
      `core::iter` declares a `Scan` too
      ([F15](FRICTION.md#f15-fixed-a-direct-import-did-not-win-over-a-name-seen-through-another-import)).
      A wrong request (unknown or repeated column, empty `select`, a constant of the wrong
      type) is the new `ErrorKind::InvalidRequest`.
- Done: Implement `schema()` without decoding column values. It lists the leaf columns of any
      flat schema from the footer alone, so a file that `plan` refuses (INT64, optional
      columns) can still be inspected. A nested schema is `Unsupported`.
- Done: Build one shared scan plan. Resolve projected columns and filter-only columns,
      check engine capabilities, and retain explicit row selection.
      `Scan::plan(engine)` gives a `ScanPlan`: the columns in decode order (the filter
      column first, marked output, filter only, or both), the output order, the predicate,
      and each row group as a row range with the byte range of each planned chunk. Chunks are
      checked against the file's data region and the row counts, so the two malformed
      fixtures cut inside their pages are refused before any page is read. Both engines have
      the same capability table today (`engine_reads`).
- Done: Implement `explain(engine = cpu | apple_gpu)` with the proposed work and
      unsupported-capability diagnostics. A refused file or request gives its reason as text.
      `tests/vx/scan.vx` checks schema, plans, explain text and every refusal, against the
      chunk offsets and row counts in `fixtures/generated/manifest.json`. Each check failed
      when the code it covers was broken on purpose.
- Done: Refuse only the columns a scan reads. `plan` ran `check_file`, which refused the whole
      file when any column was unsupported, so selecting `id` from a file that also had an
      INT64 column failed. Now `plan` runs `check_file_shape` (encryption, a nested schema,
      metadata that contradicts itself, for every column) and `check_column` for each column
      it decodes, the filter column first. `check_file` still checks every column.
      `fixtures/generated/unsupported/mixed.parquet` has `id` and `value` beside an INT64, an
      optional and a Snappy column; `tests/vx/scan.vx` plans a scan of `id` and `value` and is
      refused for each of the other three.
- [#52][52] Extend row selection from row-group ranges plus one predicate to the range, mask and
      predicate filter that [polars.md](references/polars.md#5-decode) describes, split at
      page boundaries, when page decoding needs it.

### CPU and Metal execution

- Study Polars and benchmark against it, before page decoding is designed. Today the only
      baseline is pyarrow's `read_metadata`; Hardwood is a design reference, not a benchmark.
  - Done: Write `docs/references/polars.md`, as `hardwood.md` is written: how `polars-parquet`
        reads metadata and page headers, decodes PLAIN values into Arrow arrays, plans a
        projected and filtered scan (row-group pruning, predicate pushdown), schedules work
        across threads, and bounds memory in streaming. Pin the revision read, and record
        the options it gives for Vinyl's page decode and `batches()`.
        [polars.md](references/polars.md), read at `4ba28fb5`. Its
        [section 11](references/polars.md#11-what-vinyl-can-adopt) maps each idea to a TODO
        item.
  - [#53][53] Add pinned Polars to the benchmarks: `read_parquet_schema` next to pyarrow on the
        wide footer now, and `scan_parquet` with a projection and a filter on the
        initial-scope fixtures once pages decode. Record versions, hardware and medians in
        [THRIFT.md](THRIFT.md#measurements), and later in the milestone benchmarks below.
- Done: Study cuDF's Parquet reader before GPU page decoding is designed. Polars' GPU engine
      hands the plan to `cudf_polars` (in the RAPIDS cuDF repository), which reads Parquet with
      libcudf, so `polars-parquet` has no GPU path to learn from
      ([polars.md](references/polars.md)). Write `docs/references/cudf.md` with the same
      outline: how page decode is split across GPU threads, what runs on the host first (page
      headers, decompression), how the chunked reader bounds output and temporary memory, and
      how `cudf_polars` decides what the GPU supports. Note that Polars falls back to CPU
      silently unless `raise_on_fail=True`; Vinyl's forced GPU mode must report instead. Pin
      the revision read, and record what carries over to Metal.
      [cudf.md](references/cudf.md), read at `5f02c053`. Its
      [section 11](references/cudf.md#11-what-vinyl-can-adopt) maps each idea to a step of
      ENGINES.md's order of work.
- Done: Decode the supported pages into typed columns on CPU and Apple GPU.
      CPU metadata parsing is shared. GPU value decoding must actually use Metal.
      The plan is in [DECODE.md](DECODE.md).
  - Done: CPU: decode one column chunk. `decode_chunk` in `src/file/pages.vx` walks the pages,
        checks each one against the chunk, and writes the values into one `Vec<i32>` or
        `Vec<u32>` (FLOAT bits). `tests/vx/decode.vx` checks each refusal and every chunk of
        the four fixtures in scope.
  - Done: Split `decode_chunk` into the page walk (layer 1) and element functions (layer 2), as
        [ENGINES.md](ENGINES.md) describes. `pages_of` returns one checked `PageSpan` per page;
        `plain_i32_at` and `plain_u32_at` in `src/values/plain.vx` read a value from a tensor in any
        memory. `tests/vx/decode.vx` passes unchanged, `tests/vx/plain.vx` checks the element
        functions, and `probes/apple_gpu/plain_values.vx` runs them in a Metal kernel. The
        decode speed is unchanged (8 ms for 64 MiB at `-O3`).
  - Done: CPU: the filter's row selection, and `collect` (DECODE.md, steps 2 and 3), with host
        Arrow arrays (`arrow`) and the CPU driver (`exec::cpu`). `collect(&mut scan, &mut
        CpuExecutor {})` (src/exec/executor.vx) plans for the driver's engine and returns a
        `HostBatch`. The comparisons are layer 2 element functions (src/values/compare.vx). The driver
        works one column at a time, so one decoded chunk is in memory at once.
        `tests/vx/compare.vx` checks every operator against the language's own; `tests/vx/collect.vx`
        checks every operator, projections and refusals on the four fixtures; and
        `tests/vx/collect_reference.vx` matches the pyarrow references.
  - Done: Apple GPU, in the steps of [ENGINES.md](ENGINES.md#order-of-work):
    - Done: 3a: the work list on the host. `collect` maps the file once (`LocalFile::map`),
          walks every planned chunk's pages into a `WorkList` (`src/file/work.vx`), then runs the
          driver; the CPU driver decodes from it with `decode_spans`. `tests/vx/work.vx`
          checks the spans, the decoded values and the first error against chunk-by-chunk
          decoding. PR #21.
    - Done: 3b: decode on the GPU, without the filter. `src/exec/gpu.vx` (`GpuExecutor`),
          imported only by builds with a machine file (R4). One view of the mapped file,
          read in place with no copy (E1); each column's spans over all row groups as
          device tensors; one kernel launch per column, one lane per output row, finding its
          page by binary search (R9, `probes/engines/row_per_lane.vx`). Device arrays, one
          holder per memory kind (F17), and `to_host()` that copies into a host tensor in the
          same scope (F18). A file of 2 GiB or more is `Unsupported` on the GPU until views
          are split into windows (R8). Done when `collect` through `GpuExecutor` matches the
          references without a filter (`full`, `project_id`) on Metal, with dispatch
          confirmed, and with `VX_METAL=0`.
          `tests/gpu/collect_gpu.vx` compares every fixture in scope and five projections with
          the CPU driver, bit for bit, and `tests/gpu/page_of.vx` checks the search on tables
          with empty pages; `scripts/test-gpu.sh` runs both on every code generator, on Metal
          with the expected launches and with `VX_METAL=0`. `plan` refuses a filter on the GPU
          until 3c. The search has no contract (F21, ENGINES.md R10).
    - Done: 3c: the filter on the GPU. A comparison kernel writes a `u8` mask; a prefix sum
          gives each selected row its slot; each slot searches the prefix sums for its row,
          then gathers (R9). Check first whether Vx has a prefix sum for Metal. Done when
          every reference case matches on Metal and with `VX_METAL=0`.
          Vx has none ([Vx#3872](https://github.com/vx-lang/Vx/issues/3872) asks for one across lanes), so `select_rows`
          (`src/exec/gpu_select.vx`) ranks each block of 256 rows serially in the block, sums the
          block counts on the host, and lets each selected row's lane search for its row.
          `tests/gpu/collect_gpu.vx` matches the CPU driver bit for bit on every operator with
          the constants of `tests/vx/collect.vx`, five projections and four fixtures (1,344
          launches, all confirmed); `tests/gpu/select.vx` checks 42 masks.
- Done: Evaluate the comparison on the selected engine. Apply one consistent row
      selection across columns, including when page boundaries differ.
      Both drivers select row numbers, not positions in a page: the CPU per row group, the GPU
      over the whole file. Every output column is read at those rows, whatever its pages.
- Done: Preserve row order across pages, row groups, and scheduled work.
      Rows come in page order within a row group, row groups in file order, and batches in
      file order, one at a time. Nothing is scheduled out of order yet; `tasks` across chunks
      or a prefetch must keep this (BATCHES.md, "Failures", rule 3).
- Done: Define owning, Arrow-compatible column batches with explicit execution
      location and backing-buffer lifetime.
      `HostBatch` (src/arrow.vx) and `DeviceBatch` (src/exec/gpu.vx): the type says where the
      batch is. Each array owns its tensor, which neither driver makes as a view of the file,
      so a batch outlives its scan and its mapping. `to_host()` copies a device batch into a
      host one. One holder per memory kind while F17 stands.
- Done: Implement `batches(engine, memory_budget)` with bounded work in flight,
      backpressure, and documented behavior when the budget cannot admit work.
      Distinguish reader working memory from batches retained by the caller.
      [BATCHES.md](BATCHES.md): `batches(&mut scan, executor, budget)` in src/exec/executor.vx, an
      `Iterator` of whole row groups packed to the budget by each driver's `cost`, counted in
      decoded bytes from the metadata. One batch in flight, pulled by the caller. A row group
      that does not fit is `OverBudget`, after the batches before it. A returned batch is the
      caller's and is not counted. `tests/vx/batches.vx` and `tests/gpu/batches_gpu.vx`.
  - [#54][54] The failure-point test on a real malformed file: a variant of
        `multi_page_groups.parquet` whose last row group's first page header is cut short
        (`scripts/parquet_fixture_variants.py`; needs pyarrow to generate).
  - [#55][55] Check the count against the program's real peak memory (BATCHES.md, open questions).
  - [#56][56] Measure a view of only the run's pages for the GPU, on a large file, against the view
        of the whole file at each batch.
- [#57][57] Implement `to_host()` and `collect(engine = cpu | apple_gpu)`. Collection
      returns a host table and necessarily retains the full result.
- [#58][58] Run a Vx GPU consumer on decoded GPU batches without an obligatory host copy.
- [#59][59] Handle completion, cancellation, and errors without leaking resources or
      releasing buffers while outstanding GPU work still uses them.

### Acceptance and measurements

- [#60][60] Compare both engines with reference results for every supported fixture and
      API. Include empty results, filter-only columns, and floating-point edge cases.
- Done: Verify unsupported-feature errors and forced GPU behavior. Run mutation
      tests against metadata and page data on both execution paths. ([#61][61].)
      `tests/gpu/forced_gpu.vx` scans 28 fixtures outside the GPU's scope (nulls, dictionaries,
      Snappy, ZSTD, the default writers' files, strings, the unsupported and malformed files)
      through `GpuExecutor` (eight malformed ones fail at the footer, before an engine is chosen;
      the test checks the rest): `collect` and `batches` fail with the GPU plan's error, or with the
      page walk's, the CPU's own when it fails too and `Unsupported` when the CPU reads the file,
      so the GPU never hands a scan to the CPU; `explain` gives the reason; no kernel launches.
      Then 3,619 mutated copies of single, edges, multi_page_groups and types, each byte three
      ways and 200 seeded changes of 1 to 4 bytes, alternately in the pages and in the footer,
      scanned whole and with `value > 20.0` on both engines: 3,760 scans give the same rows and
      bits, the rest fail on both with the same kind and offset, none is refused by the GPU
      alone, and the 13,496 launches that the test expects are Metal's. `tests/vx/mutated_files.vx` mutates the same
      way every fixture the CPU reads (16, with nulls, dictionaries, Snappy, ZSTD and the default
      writers' files; 8,930 copies): each opens, plans and reads to a value or a `ParseError` at
      an offset inside the file, and `batches` at its smallest budget delivers `collect`'s rows,
      or fails after whole batches when `collect` fails. Injected faults each fail a test: a GPU
      plan that accepts optional columns, `batches` that goes on after an error, an error offset
      outside the file. One survives: the GPU's refusal of dictionary pages that the metadata
      does not list (`only_plain_pages`), as no fixture hides its dictionary; #78 removes it.
- [#62][62] Verify memory behavior with a slow consumer and multiple batches.
- [#63][63] Publish end-to-end CPU and Apple GPU timings, time to first batch, throughput,
      and peak memory. Report reading, decoding, filtering, and host access separately.
- [#64][64] Separate first-use compilation from steady-state execution. Record hardware,
      compiler revision, dataset, cache conditions, and baseline-reader versions.
- [#65][65] Set up repeatable small-file and large-scan benchmarks for the initial scope.
      Record pyarrow, arrow-rs, and Polars CPU baselines with pinned versions.
      Add cuDF GPU comparisons when compatible hardware is available.
      So far only the footer is compared with another reader, and not like for like: pyarrow's
      `read_metadata` (36 ms on the wide footer) reads the file and decodes every field, while
      Vinyl's decode (14.1 ms) skips the statistics and the fields it does not use
      ([THRIFT.md](THRIFT.md#measurements)). No reader has been timed on column data. pyarrow
      26.0.1 runs on the Apple machine through `uv` since 2026-12-02.
  - Done: Generate a large file in scope with pinned pyarrow, about 1 GB: required `INT32` and
        `FLOAT` columns, `PLAIN`, uncompressed, several row groups, written by a script beside
        `scripts/generate-wide-footer.py`, not kept in the repository.
        `scripts/generate-scan-file.py`: 125,000,000 rows in 16 row groups, 1.0 GB.
  - Done: Time the same scans in each reader: every column, a projection, and a filter that keeps
        about 1%, 50% and all rows. pyarrow `read_table(columns=, filters=)`, Polars
        `scan_parquet(..).select(..).filter(..).collect()`, and Vinyl's `collect` and `batches`
        on the CPU and the Apple GPU. Each reader's output checked against the others'.
        `benchmarks/scan_report.sh` (`scan_baselines.py`, `scan_speed.vx`,
        `scan_speed_gpu.vx`); every reader gives the same rows and checksum on every scan.
  - Done: Report time to first batch, throughput and peak memory for each, with the Vx revision,
        reader versions and hardware, and whether the file was in the page cache. Keep Vx's
        first-use compilation apart from the steady state (the item above).
        [BENCHMARKS.md](BENCHMARKS.md). The memory numbers are recorded but not comparable yet.
  - Done: Trace Vinyl's CPU filter: `lt1` takes 436 ms against 193 for Polars on one thread,
        while an unfiltered read matches it. Candidate: the bit-level FLOAT comparison
        (`f32_bits_matches`) chosen per value.
        It was the comparison: 241 of the 436 ms went to selecting rows, and the branchy bit
        predicates with a per-value operator cost 6 times the hardware `<`
        (`probes/filter_select.vx`). The CPU driver now compares keys against a range prepared
        once per scan (`i32_range`, `f32_bits_range`, `key_in` in src/values/compare.vx;
        DECODE.md, step 2), tested against `i32_matches` and `f32_bits_matches` in
        `tests/vx/compare.vx`: `lt1` 286 ms, `lt50` 336 (were 515). The GPU keeps the
        definitions, as the range was slower in its kernel.
  - [#66][66] The rest of the CPU's filtered reads (BENCHMARKS.md, "What is left on `lt1`"): read
        only the selected rows of an output column from its PLAIN pages, as the GPU does, when
        few rows are kept; and compare the filter column as it is decoded, without a decoded
        chunk. Each column of `lt1` is decoded whole today, about 85 ms each.
  - [#67][67] Give each GPU batch a view of only its pages (FRICTION.md, I4): the GPU's `batches`
        take 1,123 ms for `lt1` against 186 for its `collect`.
  - [#68][68] Measure memory that compares across readers: Vinyl's working memory apart from the
        mapping, or every reader's peak under the same conditions.
  - [#69][69] Threads in the CPU driver (`tasks` across chunks), then the same table.

Done when: all proposed milestone APIs work on CPU and Apple GPU for the stated
scope, both engines match references, malformed inputs return errors, and a GPU
consumer uses decoded batches. Memory behavior and performance are measured.
This establishes the foundation rather than a fastest-reader claim.

## Alpha — a demoable reader

Tracking issue: [#41][41].

Planned 2026-12-09. Measurements and benchmarks wait until after the alpha: the open
measurement items of milestone 1 and the measurement items of milestones 2 and 3 stay open, and
no step below is blocked on them. Correctness checks are not deferred: each step lands with
fixtures, references, malformed-input tests and the corpus walk, as before.

Scope: any numeric table that pinned pyarrow or pinned Polars writes with default settings
opens on the CPU: `INT32`, `INT64`, `FLOAT`, `DOUBLE`, `BOOLEAN`, required or nullable, plain or
dictionary-encoded, uncompressed, Snappy or ZSTD. A string column, or any other unsupported column, is
refused with an error that names the column, and only when the scan reads it (as today). The
Apple GPU keeps its own support list, and a forced GPU scan of a column outside it is refused,
never run on the CPU. Each step is one PR, in this order, and the CLI shows each one.

- Done: **A1. A `vinyl` command-line program**, over today's scope. Pure Vx, built by a script
      beside the test scripts. `vinyl schema FILE`, `vinyl explain FILE ...`, and
      `vinyl scan FILE [--select a,b] [--filter 'x > 20'] [--engine cpu|apple_gpu]
      [--limit N]`, which prints the rows as a table, the row count and the time taken.
      `--batches BUDGET` streams `batches` and prints each batch's size. Errors print their
      kind, offset and reason, and exit nonzero. Done when a test runs each command on the
      fixtures, compares the output with expected text, and checks the exit code of a refused
      file, a malformed file and a wrong request.
      `cli/` (`app.vx`, and a `main` for each build: `main_gpu.vx` needs the machine file),
      `scripts/build-cli.sh` into `build/vinyl`. `scripts/test-cli.sh` runs the 32 cases of
      `tests/cli/cases.txt` against `tests/cli/expected/`, from `test-all.sh`; with `--gpu`,
      from `test-gpu.sh`, each `scan_` case runs again on the GPU and must print the same rows
      (the two `--batches` cases have GPU files of their own, as each driver packs batches by
      its own cost). Exit 1 for a file Vinyl cannot read, 2 for a wrong command line or
      request. A FLOAT prints as numpy prints it (`3.4028235e+38`). Left for A7: an unsupported
      column's error names the column, not only its byte offset.
- Done: **A2. `INT64`, `DOUBLE` and `BOOLEAN`, required, `PLAIN`.** Host arrays, filter constants
      and comparisons for each (DOUBLE by its bits, as FLOAT). On the GPU: `INT64` and `DOUBLE`
      as 64-bit integers and bits (Metal has no `double`), with the DOUBLE comparisons checked
      as F6 checks FLOAT's; `BOOLEAN` is bit-packed, decoded on the GPU or refused there.
      ([#70][70].) `plain_i64_at`, `plain_u64_at`, `plain_bool_at` (src/values/plain.vx);
      `i64_matches`, `f64_bits_matches` and 64-bit key ranges (src/values/compare.vx,
      float_compare.vx), checked against `i64` and `f64` operators in `tests/vx/compare.vx`; a
      BOOLEAN compares as 0 or 1, so false < true. `HostInt64Array`, `HostFloat64Array` and
      `HostBooleanArray`, an Arrow bitmap. The GPU decodes all three: a BOOLEAN lane builds one
      byte of the bitmap. `fixtures/generated/types.parquet` (pinned pyarrow: one column of each
      type, edge values, pages of 10 values, row groups of 257) has 8 reference queries in
      `tests/vx/collect_reference.vx`; `tests/gpu/types_gpu.vx` compares 98 GPU scans of it with
      the CPU's, bit for bit; `scripts/probe-apple-gpu.sh` checks the DOUBLE predicates on 2320
      pairs against Python's binary64, as F6's probe does FLOAT's. The CLI parses INT64, DOUBLE
      and `true`/`false` constants and prints each type. The corpus manifest now counts 3
      supported files: `empty_data_pages_v1.parquet` reads its 3 rows, as upstream says, and
      `overflow_i16_page_cnt.parquet` its 40000. Pinned pyarrow 26.0.1 reads none of the first
      one's rows: Arrow C++ takes a data page without values as the end of its column chunk, a
      confirmed bug ([apache/arrow#55342](https://github.com/apache/arrow/issues/55342), with
      a fix in review in apache/arrow#54582). The
      AST code generator's F24 was worked around in `room` (src/exec/cpu.vx), until Vx fixed it
      at `a38be4acc5c6`.
- Done: **A3. Nullable flat columns.** The RLE/bit-packed hybrid decoder, definition levels
      (maximum level 1), and Arrow validity bitmaps in the host arrays. A null never matches a
      comparison. The CLI prints nulls. The GPU refuses nullable columns until it decodes the
      levels. ([#71][71].) `next_run`, `unpacked_at` and `read_levels` (src/values/hybrid.vx),
      for bit widths 0 to 32, so A4's indexes reuse them; `tests/vx/hybrid.vx` round-trips
      random streams from an encoder of its own (RLE and bit-packed runs, cut padding) at every
      width and checks each refusal. The page walk counts each page's values from its levels and
      checks its size; `decode_spans` gives a value per row, 0 in a null's slot, and a validity
      byte per row (docs/DECODE.md, "Optional columns"). `Validity` on each host array: an Arrow
      bitmap and the null count, left out with no nulls. `fixtures/generated/nullable.parquet`
      (pinned pyarrow: required `id`, one optional column of each type with its own nulls, an
      all-null column, pages of 10 rows, row groups of 257) has 9 reference queries in
      `tests/vx/collect_reference.vx`, which also check null counts and zeroed null slots; the
      fixture generator decodes each page's levels with an independent Python reader and checks
      the count against pyarrow's nulls. `tests/vx/batches.vx` sweeps budgets over it, null for
      null. The corpus manifest now counts 4 supported files: `int32_with_null_pages.parquet`
      (parquet-mr) reads its 1000 rows and 275 nulls as pyarrow does, checked through the CLI.
      `unsupported/nullable.parquet` is gone, and the mixed fixture's optional `note` now reads.
      The CLI prints `null`, and `explain` marks an optional column; a forced Apple GPU scan of
      one is refused ("the Apple GPU does not read optional columns yet").
- Done: **A4. Dictionary encoding.** Dictionary pages, `RLE_DICTIONARY` and `PLAIN_DICTIONARY`
      data pages, with each index checked against the dictionary's size. CPU first; the GPU
      refuses them until it decodes them. A chunk may switch to `PLAIN` pages once the
      dictionary outgrows the writer's limit (about 1 MiB), so the decoder picks the encoding
      per page, and a fixture with enough distinct values to force that switch is part of the
      step. Evaluate the filter once per dictionary entry into a per-index match table, then
      select rows by index, rather than comparing each decoded value. ([#72][72].) The page walk
      reads the dictionary page (`DictionaryPageHeader` in src/file/metadata.vx) and checks every
      index of each dictionary-encoded page with `read_indices` (src/values/hybrid.vx), so
      `decode_spans` looks values up with no check; a chunk's range starts at its dictionary page
      (`chunk_start`, src/scan.vx). `decode_indexed` keeps each row's index, and the CPU filter
      compares each entry once into `match_table` (src/exec/cpu.vx); `cost` counts the indexes,
      the dictionary and the table (docs/DECODE.md, "Dictionary encoding"). tests/vx/decode.vx
      decodes hand-built dictionary chunks and checks 12 refusals with kind, offset and page;
      tests/vx/hybrid.vx round-trips random indexes at every bit width.
      `fixtures/generated/dictionary.parquet` and `dictionary_v1.parquet` (pinned pyarrow, format
      2.6 with RLE_DICTIONARY and 1.0 with PLAIN_DICTIONARY; 8 columns, pages of 10 rows, row
      groups of 257) have 10 reference queries each in `tests/vx/collect_reference.vx`; `id` and
      `wide` switch to `PLAIN` pages in every row group, as the generator lowers
      `dictionary_pagesize_limit` to 256 bytes to keep the files small (the switch is the same
      at pyarrow's 1 MiB default), `flag` stays `PLAIN` (pyarrow writes no BOOLEAN dictionary),
      and `gone` has a dictionary of no entries. The generator decodes every page with an
      independent Python reader and checks each chunk against pyarrow, and the metadata
      reference checks each `DictionaryPageHeader` with Apache Thrift. `tests/vx/batches.vx`
      sweeps budgets over it and states the cost of a dictionary chunk. Breaking the match
      table, the look-up, the walk's index check, the chunk start, the look-up of an output
      filter column, the spread of optional indexes, or the cost's dictionary term each fails a
      test. The corpus manifest now counts 5 supported files:
      `column_chunk_key_value_metadata.parquet` (a dictionary page and no data page) joins, and
      the numeric columns of `alltypes_dictionary.parquet`, `alltypes_plain.parquet` and
      `plain-dict-uncompressed-checksum.parquet` read as pyarrow does, checked through the CLI.
      `unsupported/dictionary.parquet` is gone. `explain` marks a dictionary column; a forced
      Apple GPU scan of one is refused ("the Apple GPU does not read dictionary-encoded columns
      yet"), at plan time and again in the driver if a chunk's metadata hides its dictionary.
- Done: **A5. Snappy, in Vx.** Decompression only, on the CPU, with declared and actual lengths
      checked and allocations bounded by the page header. Compared with a reference codec on
      the fixtures and the corpus, and on synthetic streams that sweep the fraction of output
      produced by copies from 0 to 100% (mostly-copy input is limited by tokens per step,
      mostly-literal input by bytes moved). A GPU scan of a compressed column is refused until the
      staging is designed (milestone 3). ([#73][73].) `snappy_decompress` (src/codec/snappy.vx)
      decodes one raw block into a buffer and refuses every token that would read past the block
      or write past the declared length, with the file offset of its tag. The page walk
      (`walk_pages`, src/file/pages.vx) decompresses each page of a SNAPPY chunk, dictionary page
      included, into one buffer for the chunk, and checks the levels and indexes there; the
      chunk's spans index the buffer, which the work list keeps, so the decoders did not change
      (docs/DECODE.md, "Snappy compression"). Before anything is allocated, a page may not claim
      more than 22 bytes for each compressed byte (a 3-byte copy writes at most 64), and a chunk's
      pages may not decompress past its `total_uncompressed_size`, which `CpuExecutor::cost` now
      counts for each compressed chunk of a run. `tests/vx/snappy_vectors.vx`
      (`scripts/generate-snappy-vectors.py`): 38 blocks from a token-level encoder of its own and
      from pyarrow's compressor, the copy-share sweep among them, each decompressed by pinned
      pyarrow to the same bytes, and 16 malformed blocks, each refused with its kind and offset
      and by pyarrow too. `tests/vx/decode.vx` checks hand-built Snappy chunks and each refusal of
      the walk. `types_snappy`, `nullable_snappy` and `dictionary_snappy` (pinned pyarrow; each
      page decompressed with pyarrow's codec and checked by the generator's own page reader) match
      every reference query through `collect`, and `batches` sweeps them. Breaking any of the 29
      checks of the decoder, the walk, the plan or the cost fails a test. The corpus manifest now
      counts 9 supported files: `datapage_v1-snappy-compressed-checksum`, `dict-page-offset-zero`,
      `nan_in_stats` and `single_nan` join, and they and the numeric columns of
      `alltypes_plain.snappy` read as pyarrow does, checked through the CLI. `explain` marks a
      Snappy column; a forced Apple GPU scan of one is refused ("the Apple GPU does not read
      compressed columns yet"). `unsupported/snappy.parquet` is gone, `unsupported/zstd.parquet`
      takes its place until A5b, and `mixed`'s `note` is Snappy. Speed, recorded and not a gate:
      3.1 GB/s with no copies down to 1.5 GB/s with all copies (`benchmarks/snappy_speed.vx`,
      Apple M2 Pro, Vx `a41e74d89a85`), against 6.0 to 4.3 GB/s for pinned pyarrow on the same
      blocks. Found F25 (a reference to a field of a `Vec` element) and met F26 (Vx#4827, a `match` binding named like the `let mut` it is assigned to, on the AST code generator).
- Done: **A5b. ZSTD, in Vx.** Pinned Polars compresses with ZSTD by default (A6), so the
      alpha reads it as well as Snappy, under A5's rules: decompression only, on the CPU, sizes
      checked against the page header, allocations bounded by it, every malformed frame refused
      with a file offset, and a comparison with pinned pyarrow's codec on the fixtures and the
      corpus. A GPU scan of a compressed column is refused. ([#137][137].) `ZstdDecoder`
      (src/codec/zstd.vx) adapts the decoder of [vx-lang/securl](https://github.com/vx-lang/securl)
      (`src/securl/zstd.vx` at `54cac698`, RFC 8878) from a streaming decoder to one whole page of
      known size: it decodes straight into the chunk's buffer, which is the history of its
      matches, and refuses a match that reaches before its own frame. The page walk keeps one
      decoder for a chunk and checks a page against ZSTD's bound (2^15 bytes for each compressed
      byte: an RLE block of 4 bytes writes 128 KiB) besides the chunk's `total_uncompressed_size`
      (docs/DECODE.md, "ZSTD compression"). `tests/vx/zstd_vectors.vx`
      (`scripts/generate-zstd-vectors.py`): 22 inputs, 13 from pyarrow's compressor at levels -5
      to 19 (several blocks, a window descriptor) and 9 built (raw, RLE, no content size, a
      checksum, skippable and back-to-back frames, RLE sequence tables), each decompressed by
      pinned pyarrow to the same bytes, and 23 malformed inputs, each refused with its kind and
      offset and by pyarrow too. `tests/vx/decode.vx` checks hand-built ZSTD chunks and each
      refusal of the walk, a match into the page before among them. `types_zstd`,
      `nullable_zstd` and `dictionary_zstd` (pinned pyarrow, 80 chunks) match every reference
      query through `collect`, `batches` sweeps them, and the CLI gives their Snappy twins'
      rows. None of the corpus's 8 files with ZSTD chunks is in scope (each has strings, an
      encoding, nesting or V2 pages), so the supported count stays at 9; instead
      `scripts/test-thrift-corpus.sh` decompresses their 1047 ZSTD pages with Vinyl and compares
      each with pyarrow's output (`scripts/generate-zstd-corpus-pages.py`). Breaking any of 10
      checks of the decoder and the walk fails a test. `explain` marks a ZSTD column, and
      `unsupported/zstd.parquet` gives way to `unsupported/gzip.parquet`; `mixed`'s `packed` is
      GZIP now. Speed, recorded and not a gate: 0.78 to 0.87 GB/s on
      compressed frames of 4 MiB at levels 3 and 1, and 1.6 GB/s on runs
      (`benchmarks/zstd_speed.vx`, Apple M2 Pro, Vx `a41e74d89a85`), against 1.1 to 2.4 GB/s for
      pinned pyarrow on the same frames. Met F27 ([#143][143], Vx#4913), which securl's
      `read_seq_table` meets too: it is edited to stay on the flat code generator.
- Done: **A6. The page version that pinned Polars writes by default.** Check it first. If it is
      V2, add `DATA_PAGE_V2` (levels uncompressed, values after them), with the quirks in
      [polars.md](references/polars.md#9-quirks-of-real-world-files). ([#74][74].) It is V1:
      pinned Polars 2.2.0's `write_parquet` with default settings writes `DATA_PAGE` in every
      chunk, so no V2 work is needed for the alpha (`DATA_PAGE_V2` stays in milestone 2, [#79][79]).
      Its other defaults: ZSTD compression (now A5b), every column optional even with no nulls
      (A3), PLAIN or dictionary pages by Polars' choice (A4), no logical type on these types, and
      an offset index, which Vinyl ignores. The same table written uncompressed reads through the
      CLI, and a filter on its nullable column gives the rows Polars gives.
- Done: **A7. Alpha acceptance.** Fixtures written by pinned pyarrow and pinned Polars with
      default settings, numeric columns only, with and without nulls, match their references
      through `collect` and `batches` on the CPU, and through every GPU-supported column on the
      GPU. A table with a string column opens, and a scan that skips it works. The corpus walk
      reports the new accepted count. README's status and support matrix say what the alpha
      reads on each engine, and the release is tagged `v0.1.0-alpha`.
      ([#75][75].) `pyarrow_defaults` and `polars_defaults` (one numeric table of
      1,025 rows, each type with nulls and without, written with no settings: pyarrow's Snappy,
      dictionaries and required columns; Polars' ZSTD, optional columns and dictionaries for
      few-valued integers) and `pyarrow_strings` and `polars_strings` (with a string column,
      `name`) come from `scripts/parquet_fixture_defaults.py`, which checks each writer's shape.
      Every reference query matches pyarrow through `collect` (`tests/vx/collect_reference.vx`)
      and `batches` (`tests/vx/batches.vx`) on the CPU; the string tables open, list `name` in
      their schema, refuse a scan that reads it at its schema element, and read every scan that
      skips it. The Apple GPU supports no column of these files: each is compressed, and most
      are optional or dictionary-encoded too, so `tests/vx/scan.vx` checks that it refuses every
      column with one of those reasons. The corpus walk accepts the metadata of 12 files: the 9
      that the manifest counts as supported, and `datapage_v2_empty_datapage.snappy`,
      `empty_data_pages_v2` and `page_v2_empty_compressed`, whose V2 pages `check_page` refuses. README's status and
      support matrix say what each engine reads. Tagged `v0.1.0-alpha` at `4a7d753` (PR #145).

## Milestone 2 — broader flat-column support

Tracking issue: [#42][42].

- [#76][76] Extend fixtures, references, and the corpus manifest for each added feature.
- Covered by A2 ([#70][70]): Add `INT64`, `DOUBLE`, and `BOOLEAN`. Check engine capabilities explicitly,
      including Apple GPU limitations, without reducing numeric precision.
- [#77][77] Add RLE/bit-packed decoding, nullable definition levels, and validity bitmaps.
      The CPU half is A3 ([#71][71]); left: definition levels and validity on the GPU.
- [#78][78] Add dictionary pages and checked `RLE_DICTIONARY` indices.
      The CPU half is A4 ([#72][72]); left: dictionary decoding on the GPU. The kernels must check
      each index against the dictionary, which the page walk leaves to the reader ([#153][153]).
- [#79][79] Add data page V2, including its separate level and compressed-value sections.
- [#80][80] Extend CPU and Metal execution where supported. Document each engine's limits.
- [#81][81] Measure performance and generated-code quality for each common decode path.
- Done: Decode optional columns without per-row validity work when a page has no nulls
      ([#149][149]). The page walk's count of present values (`present == num_values`) lets the
      CPU skip reading the levels and `spread`, `place` sets a chunk's validity a byte at a time,
      a filter skips `drop_nulls`, and the nulls are counted a byte at a time. On 10,000,000 rows,
      uncompressed (`benchmarks/scan_speed.vx`, `phases`, `full`), an optional PLAIN column went
      from 90 to 28 ms (16 required) and an optional dictionary one from 117 to 55 (44 required);
      placing the validity of pyarrow's default 125,000,000-row file from 585 to 91 ms. Seven
      mutations of the new paths each fail `scripts/test-vx.sh`.
- Done: Read each dictionary-encoded page's indexes once on the CPU ([#153][153]). The page
      walk read every index to check it against the dictionary, and the decode read them again.
      First both reads got faster (#164): a bit-packed index is read as one 8-byte word, a run's
      largest index is checked once after it, and the walk reads no index when the dictionary has
      an entry for every value of the bit width. Then the walk stopped reading them: it checks
      the runs (`check_index_runs`), and the reader of the indexes checks each against the
      dictionary as it reads it (`check_indexes`; `decode_rows` checks every page first). The
      error is the one a full walk gave: on a walk failure, a bad index on an earlier page or
      chunk is reported first, and so it is when a driver fails (`WorkList::first_error`). On
      10,000,000 required rows, uncompressed, two dictionary columns of 1,000 entries with
      random indexes (`phases`, `full`), the walk went from 45 to 5.5 ms and the scan from 112 to
      75, as with 1,024-entry dictionaries (74); `lt1` from 92 to 72 and `lt50` from 116 to 97,
      same checksums and peak memory. Tests: the walk accepts a bad bit-packed index and every
      reader refuses it at the walk's offset and page (tests/vx/decode.vx), and four mutated
      copies of dictionary.parquet fail `collect` as decoding chunk by chunk does, also with a
      later chunk broken (tests/vx/work.vx); seven mutations of the new paths each fail them.
- Done: Place the validity of a chunk that has nulls a byte at a time, not a bit at a time
      from a byte per row ([#155][155]). `place_bits` packs eight rows into each whole byte (and
      BOOLEAN values with it), `count_nulls` counts a byte's zero bits without a loop, `spread`
      moves values with no branch on each row's validity, and `read_levels` reads a bit-packed
      level as a word and checks a run's largest level once, as `read_indices` does. On
      10,000,000 rows, uncompressed, two optional PLAIN columns with random nulls (`phases`,
      `full`): 98 to 60 ms at 1% null, 144 to 85 at 10%, 180 to 79 at 50% and 120 to 73 at 90%;
      placing went from 40 to 7 ms at every fraction, and at 50% the decode from 106 to 50.
- [#159][159] Prove with Z3 that the float bit comparisons (`f32_bits_cmp`, `f64_bits_cmp`,
      `f32_bits_range`) agree with IEEE 754 for every pair of inputs: NaN, ±0, subnormals.

Done when: every newly claimed flat uncompressed feature matches reference values
and nullability on supported engines. Unsupported combinations return clear errors,
and the CPU/GPU support matrix and benchmark report are updated.

## Milestone 3 — compression

Tracking issue: [#43][43].

- Done in A5 ([#73][73]): Implement Snappy in Vx and compare it with a reference codec.
- Done in A5b ([#137][137]): Implement ZSTD in Vx and compare it with a reference codec.
- Not doing ([#82][82], closed): Add temporary Zstd FFI behind a codec interface and document
      the Vx gap. The alpha reads ZSTD in Vx (A5b, [#137][137]), so no FFI is needed.
- [#83][83] Decide whether to support GZIP and LZ4_RAW or reject them explicitly.
- [#84][84] Bound decompression allocations and validate decoded lengths. Reuse buffers.
- [#85][85] State where decompression executes for each engine. Measure CPU staging and
      GPU data access rather than describing CPU decompression as GPU work.
- [#86][86] Extend compressed fixtures, corruption tests, corpus coverage, and benchmarks.
- [#154][154] Make the ZSTD decoder faster: 0.78 to 0.87 GB/s against 1.1 to 2.4 for pyarrow
      (A5b), and about half of a CPU scan of Polars' default file.
- [#157][157] Fuzz the decoders of untrusted page data: Snappy, ZSTD, the RLE/bit-packed hybrid
      and the page walk. Every input ends in a value or a `ParseError`; crashes become tests.
- [#158][158] Put `requires`/`ensures` on the unchecked index math of the ZSTD and Snappy copy
      loops, so each copy is proven to stay within its buffers. Measure that it costs nothing.

Done when: supported compressed files match references, hostile size declarations
return errors, and codec placement, memory use, and timings are documented.

## Milestone 4 — strings, encodings and logical types

Tracking issue: [#44][44].

- [#87][87] Add plain and dictionary `BYTE_ARRAY` and `FIXED_LEN_BYTE_ARRAY`.
- [#88][88] Compare string views with offsets-plus-data before choosing internal storage.
      Keep ownership explicit and provide Arrow-compatible output.
- [#89][89] Add `DELTA_BINARY_PACKED`, `DELTA_LENGTH_BYTE_ARRAY`, `DELTA_BYTE_ARRAY`,
      and `BYTE_STREAM_SPLIT`.
- [#90][90] Add strings, dates, timestamps with units and UTC flags, decimals, and INT96.
      Define UTF-8 validation behavior.
- [#91][91] Extend fixtures, malformed-input coverage, engine support, and benchmarks.

Done when: supported flat encodings and logical types match references, including
string ownership and logical semantics. Corpus results and measurements are current.

## Milestone 5 — selective execution and scaling

Tracking issue: [#45][45].

Basic projection and comparison filtering already ship in milestone 1.

- [#92][92] Add row-group statistics pruning, column/offset indexes, and page pruning.
- Done: Evaluate dictionary predicates once per entry and decode selected rows where
      beneficial. Compare prefiltering with full decoding across selectivities. ([#93][93].)
      A4 ([#72][72]) evaluates the filter once per entry. `decode_rows` (src/file/pages.vx)
      decodes only the selected rows of an output column: pages with none are skipped, PLAIN
      values are read at their rank, levels up to the last selected row, and dictionary indexes
      run by run (`pick_indices`). `CpuExecutor` uses it for a chunk with at most 25% of its rows
      selected, or 50% for dictionary indexes, from `benchmarks/selective_decode.vx` over
      `scripts/generate-selective-file.py` (BENCHMARKS.md, "Decoding only the selected rows": the
      two ways are equal at about 30% for PLAIN pages and 50 to 75% for dictionary indexes, and
      the selective way halves the time of a dictionary column at 1% and below).
      `ForcedCpuExecutor` forces either way; every reference query runs in all three modes, and
      `decode_rows` and `pick_indices` have tests of their own. On the CPU only; the GPU reads
      each output row by its own lane already.
- [#94][94] Tune CPU scheduling across columns, row groups, and pages. Measure 1-to-N
      thread scaling and preserve bounded memory and output order.
- [#95][95] Tune GPU page batching and overlap input with execution. Measure scheduling,
      allocation, synchronization, and data-movement costs.
- [#160][160] Model CPU threads ([#69][69]) and GPU input overlap ([#95][95]) in TLA+ before
      building them: file order, the memory budget, no buffer reused while the GPU reads it,
      and every batch before a failing page, then the error, never a successful end.
- [#96][96] Add automatic execution selection only after measurements justify decisions.
      Explain engine choices and fallback reasons. Keep forced modes available. Prior work: the
      CIKM '26 compaction paper's cost model, which learns from measured times
      ([references](references/README.md#papers)).
- [#97][97] Consider Bloom filters. Add other GPU backends only with hardware validation.

Done when: pruning and scheduling preserve results, memory stays within the
published contract, and selection strategies show measured benefits on named
workloads. Report regressions and CPU/GPU crossover points.

## Milestone 6 — nested schemas

Tracking issue: [#46][46].

- [#98][98] Add repetition levels and assemble list offsets and struct validity.
- [#99][99] Add LIST and MAP, including legacy list layouts. Use Hardwood's nested
      decoding design as one reference.
- [#100][100] Add `FINITE_VECTOR` (`LogicalType` field 20, `FiniteVectorType.num_elements`),
      added to parquet-format on 2026-11-10 (apache/parquet-format#624). It labels the
      three-level LIST group, and every non-null vector has exactly `num_elements` required,
      finite elements. Read `num_elements` from the union value, which `metadata.vx` skips
      today. Check each page's levels against it: a page that disagrees is `Malformed`, not
      decoded by the general path. Then decode at a fixed stride, with no offsets, into Arrow
      `FixedSizeList<T, n>`. The element types beyond `INT32` and `FLOAT` (`DOUBLE`, `INT64`,
      `BOOLEAN`, `DECIMAL`, `FLOAT16`) come from milestone 4. Writers and test files may be
      scarce, so expect to write fixtures by hand.
- [#101][101] Preserve the flat fast path and explicit CPU/GPU capability checks.
- [#102][102] Extend nested fixtures, mutation tests, corpus coverage, and benchmarks.

Done when: every claimed nested layout matches reference values and validity,
unsupported layouts fail clearly, and performance results are recorded.

## Expansion map

Initial scopes are stepping stones. This map records where broader support is
tracked. Future backlog items have no committed milestone yet.

| Initial scope | Future expansion | Tracked work |
|---|---|---|
| Required `INT32` and `FLOAT` | More primitive types, nullable columns, then strings and logical types | Milestones 2 and 4 |
| Plain, uncompressed data page V1 | Dictionaries, V2, compression, and further encodings | Milestones 2–4 |
| Flat schemas | Nested structs, lists, and maps | Milestone 6 |
| One local file per scan | Multi-file datasets, then remote range-readable sources | Future backlog |
| One numeric comparison | Combined predicates, null checks, membership, and string predicates | Future backlog |
| Decode then filter | Statistics pruning, row ranges/masks, dictionary predicates, and selective decoding | Milestone 5 |
| CPU and Apple GPU with forced engine selection | Automatic selection and additional GPU backends | Milestone 5 and future backlog |
| Minimal metadata fields | Metadata required by new types, encodings, pruning, and nested schemas | Milestones 2–6 |
| Bounded batches and basic scheduling | Tuned CPU parallelism, GPU batching, and overlapped input | Milestone 5 |
| One GPU consumer example | Reusable batch integration with Vx compute and Arrow consumers | Future backlog |
| Fixtures, probes, and benchmarks for the initial scope | Coverage for each new feature, hardware target, and workload | Every later milestone and completion artifacts |
| Temporary compiler workarounds and Zstd FFI | Remove workarounds as Vx improves; evaluate native Vx Zstd | Future backlog |

## Future backlog — beyond the scheduled milestones

Tracking issue: [#47][47].

Keep these items open when the initial implementation ships. Refine their scope
and acceptance conditions before assigning them to a milestone.

- [#103][103] Extend single-file scans to multi-file datasets. Define schema reconciliation,
      partition discovery, file pruning, and deterministic output ordering.
- [#104][104] Extend local input to remote range reads, starting with S3. Keep this outside
      the scheduled milestones. Evaluate non-seekable input separately, including
      whether buffering or spooling can satisfy footer access and memory limits.
- [#105][105] Extend comparison filtering to AND/OR/NOT, null checks, membership, and string
      predicates as the corresponding datatypes land. Define matching CPU/GPU semantics.
- [#106][106] Extend row selection to explicit ranges and masks for selective decoding.
      Carry this work into milestone 5 rather than fixing the API to one comparison.
- [#107][107] Extend the GPU backend set beyond Metal, starting with a CUDA feasibility
      assessment. Require execution tests and benchmarks on the target hardware.
- [#108][108] Extend the GPU consumer example into documented batch integration with Vx
      compute and Arrow consumers. State ownership, synchronization, and conversion costs.
      Vector search is a possible consumer, not a new Vinyl subsystem.
- [#109][109] Recheck F1–F5 and later friction entries when Vx changes. Remove temporary
      error representations, pointer workarounds, and allocation limits when fixes permit.
- Not doing ([#110][110], closed): Evaluate replacing Zstd FFI with Vx after compression
      support is established. Moot: A5b ([#137][137]) reads ZSTD in Vx with no FFI.
      Record the correctness and performance requirements before committing to a replacement.

- [#111][111] Add Parquet writing after the read milestones. Define its scope (types, encodings,
      codecs, row-group and page sizing, statistics) and check its files against the
      reader, pyarrow, and the parquet-testing corpus. Then revisit the CIKM '26 GPU Parquet
      compaction paper ([doi:10.1145/3799682.3840797](https://doi.org/10.1145/3799682.3840797),
      [references](references/README.md#papers)): with fast sorting, Parquet writing is its
      bottleneck.
- Done: Apply the vx-idioms skill ([minzyfox/vx-skills](https://github.com/minzyfox/vx-skills),
      kept in `.claude/skills/vx-idioms/`) to Vinyl's Vx code. ([#135][135].) The CLI prints
      only with the `&Stdout` or `&Stderr` that `main` lends it. `src/zeroed.vx` makes vectors of
      zeros safely, so the library's trusted code drops from 51 sites to 38, and each `unsafe`
      block left has a comment that names the check that makes it safe. The test helpers'
      `check` takes `at : Caller`, so a failure names the line of the check. Every public
      function has a `///` comment. `vx-format.toml` (Vx's settings, with `name: Type`) formats
      src/, cli/, tests/ and benchmarks/; probes/ and repros/ keep the lines FRICTION.md cites.
      Not taken: `requires` on public API, as contracts stay where they prove unchecked index
      arithmetic. Unused imports could not be checked: names reach a module through other
      modules' imports, so a program still compiles without one it uses.

## Out of scope for now

- Encrypted files.
- Remote storage (S3) and non-seekable input are outside the scheduled milestones,
  but remain tracked in the future backlog.
- LZO and Brotli.
- A full dataframe query engine or vector-search implementation.

## Completion artifacts

Tracking issue: [#48][48].

- [#112][112] A supported-features matrix for each engine and a list of non-goals.
- [#113][113] A pinned corpus manifest with pass, unsupported, or malformed-input results.
- [#114][114] A reproducible benchmark report covering full and selective scans, small-file
      latency, strings, nested data, compression, and GPU consumption as supported.
      Include stage timings, peak memory, CPU thread scaling, and compilation costs.
- [#115][115] Linked Vx issues with minimal reproducers or regression tests.
- [#116][116] A short retrospective on the Vx features and gaps that mattered most.

[40]: https://github.com/minzyfox/vinyl/issues/40
[41]: https://github.com/minzyfox/vinyl/issues/41
[42]: https://github.com/minzyfox/vinyl/issues/42
[43]: https://github.com/minzyfox/vinyl/issues/43
[44]: https://github.com/minzyfox/vinyl/issues/44
[45]: https://github.com/minzyfox/vinyl/issues/45
[46]: https://github.com/minzyfox/vinyl/issues/46
[47]: https://github.com/minzyfox/vinyl/issues/47
[48]: https://github.com/minzyfox/vinyl/issues/48
[49]: https://github.com/minzyfox/vinyl/issues/49
[50]: https://github.com/minzyfox/vinyl/issues/50
[51]: https://github.com/minzyfox/vinyl/issues/51
[52]: https://github.com/minzyfox/vinyl/issues/52
[53]: https://github.com/minzyfox/vinyl/issues/53
[54]: https://github.com/minzyfox/vinyl/issues/54
[55]: https://github.com/minzyfox/vinyl/issues/55
[56]: https://github.com/minzyfox/vinyl/issues/56
[57]: https://github.com/minzyfox/vinyl/issues/57
[58]: https://github.com/minzyfox/vinyl/issues/58
[59]: https://github.com/minzyfox/vinyl/issues/59
[60]: https://github.com/minzyfox/vinyl/issues/60
[61]: https://github.com/minzyfox/vinyl/issues/61
[62]: https://github.com/minzyfox/vinyl/issues/62
[63]: https://github.com/minzyfox/vinyl/issues/63
[64]: https://github.com/minzyfox/vinyl/issues/64
[65]: https://github.com/minzyfox/vinyl/issues/65
[66]: https://github.com/minzyfox/vinyl/issues/66
[67]: https://github.com/minzyfox/vinyl/issues/67
[68]: https://github.com/minzyfox/vinyl/issues/68
[69]: https://github.com/minzyfox/vinyl/issues/69
[70]: https://github.com/minzyfox/vinyl/issues/70
[71]: https://github.com/minzyfox/vinyl/issues/71
[72]: https://github.com/minzyfox/vinyl/issues/72
[73]: https://github.com/minzyfox/vinyl/issues/73
[74]: https://github.com/minzyfox/vinyl/issues/74
[75]: https://github.com/minzyfox/vinyl/issues/75
[76]: https://github.com/minzyfox/vinyl/issues/76
[77]: https://github.com/minzyfox/vinyl/issues/77
[78]: https://github.com/minzyfox/vinyl/issues/78
[79]: https://github.com/minzyfox/vinyl/issues/79
[80]: https://github.com/minzyfox/vinyl/issues/80
[81]: https://github.com/minzyfox/vinyl/issues/81
[82]: https://github.com/minzyfox/vinyl/issues/82
[83]: https://github.com/minzyfox/vinyl/issues/83
[84]: https://github.com/minzyfox/vinyl/issues/84
[85]: https://github.com/minzyfox/vinyl/issues/85
[86]: https://github.com/minzyfox/vinyl/issues/86
[87]: https://github.com/minzyfox/vinyl/issues/87
[88]: https://github.com/minzyfox/vinyl/issues/88
[89]: https://github.com/minzyfox/vinyl/issues/89
[90]: https://github.com/minzyfox/vinyl/issues/90
[91]: https://github.com/minzyfox/vinyl/issues/91
[92]: https://github.com/minzyfox/vinyl/issues/92
[93]: https://github.com/minzyfox/vinyl/issues/93
[94]: https://github.com/minzyfox/vinyl/issues/94
[95]: https://github.com/minzyfox/vinyl/issues/95
[96]: https://github.com/minzyfox/vinyl/issues/96
[97]: https://github.com/minzyfox/vinyl/issues/97
[98]: https://github.com/minzyfox/vinyl/issues/98
[99]: https://github.com/minzyfox/vinyl/issues/99
[100]: https://github.com/minzyfox/vinyl/issues/100
[101]: https://github.com/minzyfox/vinyl/issues/101
[102]: https://github.com/minzyfox/vinyl/issues/102
[103]: https://github.com/minzyfox/vinyl/issues/103
[104]: https://github.com/minzyfox/vinyl/issues/104
[105]: https://github.com/minzyfox/vinyl/issues/105
[106]: https://github.com/minzyfox/vinyl/issues/106
[107]: https://github.com/minzyfox/vinyl/issues/107
[108]: https://github.com/minzyfox/vinyl/issues/108
[109]: https://github.com/minzyfox/vinyl/issues/109
[110]: https://github.com/minzyfox/vinyl/issues/110
[111]: https://github.com/minzyfox/vinyl/issues/111
[112]: https://github.com/minzyfox/vinyl/issues/112
[113]: https://github.com/minzyfox/vinyl/issues/113
[114]: https://github.com/minzyfox/vinyl/issues/114
[115]: https://github.com/minzyfox/vinyl/issues/115
[116]: https://github.com/minzyfox/vinyl/issues/116
[135]: https://github.com/minzyfox/vinyl/issues/135
[137]: https://github.com/minzyfox/vinyl/issues/137
[143]: https://github.com/minzyfox/vinyl/issues/143
[147]: https://github.com/minzyfox/vinyl/issues/147
[149]: https://github.com/minzyfox/vinyl/issues/149
[153]: https://github.com/minzyfox/vinyl/issues/153
[154]: https://github.com/minzyfox/vinyl/issues/154
[155]: https://github.com/minzyfox/vinyl/issues/155
[157]: https://github.com/minzyfox/vinyl/issues/157
[158]: https://github.com/minzyfox/vinyl/issues/158
[159]: https://github.com/minzyfox/vinyl/issues/159
[160]: https://github.com/minzyfox/vinyl/issues/160
