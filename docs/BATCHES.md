# Batches under a memory budget (milestone 1)

How a planned scan is delivered in parts, each part within a memory budget the caller sets:
`batches(engine, memory_budget)` from [ARCHITECTURE.md](ARCHITECTURE.md#first-milestone-one-useful-scan-on-cpu-and-apple-gpu),
step 4 of [ENGINES.md](ENGINES.md#order-of-work).

Status: built ([order of work](#order-of-work)): a plan narrowed to a run of row groups, and
`batches` ([src/exec/executor.vx](../src/exec/executor.vx)) with both drivers' cost functions and
`OverBudget`, tested on the CPU and on the Apple GPU. Open: the failure-point test on a real
malformed file, and the [open questions](#open-questions).

## Decisions

| Question | Decision | Why |
|---|---|---|
| What a batch is | A run of whole row groups, in file order | Every planned column has a chunk in each row group, so a run of row groups is a complete set of rows for every column, with no page cut in two |
| How many row groups a batch takes | As many as fit the budget, packed in order | Fewer, larger batches, as cuDF's chunked reader gives ([cudf.md §8](references/cudf.md#8-parallelism-and-memory)) |
| A row group that does not fit the budget alone | The scan fails with `ErrorKind::OverBudget` when that batch is reached | The budget is a published contract. Polars and cuDF read such a row group anyway and only report it ([polars.md §8](references/polars.md#8-parallelism-and-memory), cuDF's `pass_read_limit` is "a hint"); a bound that is silently exceeded bounds nothing |
| What is counted | Decoded bytes, from the metadata, before any page is read | Polars counts compressed bytes and says memory "can be substantially larger" ([polars.md §11](references/polars.md#11-what-vinyl-can-adopt)) |
| When a malformed page is found | When its batch is reached: every batch before it is delivered, then the error | Hardwood's failure model ([below](#failures)). A walk of every page before the first batch would make the time to the first batch grow with the file, and with remote input fetch the whole file first. Every batch delivered is complete and correct; what the caller never sees is a successful end of a scan that failed (ARCHITECTURE.md: "No partial batch is presented as a successful complete result") |
| Order | File order, always | One batch at a time, so there is no out-of-order completion to undo |
| In flight | One batch | The caller pulls; the reader does nothing between calls. That is the backpressure ARCHITECTURE.md asks for, with nothing queued |

## API

```text
let mut b = batches(&mut scan, CpuExecutor {}, budget)?;   // plan and map; no page is read
loop {
  match b.next() {                                         // Option<Result<E::Output, ParseError>>
    Some(Ok(batch)) => { ... }                             // HostBatch, or DeviceBatch on the GPU
    Some(Err(e))    => { ... }                             // a malformed page, or OverBudget; then None
    None            => break,
  }
}
```

- `batches` plans for the executor's engine and maps the file. A refused plan fails here, as
  `collect` refuses it, before any page is read.
- `next` packs the next run of row groups, walks the pages of that run only, and calls the
  driver's unchanged `run`. The result is the driver's own output type: batches keep their
  execution location (ARCHITECTURE.md), and `DeviceBatch::to_host()` gives host access.
- `collect(&mut scan, &mut e)` stays. It is one batch with no budget, so a malformed page
  anywhere still fails it before any value is decoded.
- `Batches<E : Executor>` implements `core::iter::Iterator` with `type Item = Result<E::Output,
  ParseError>`. It owns the executor, the plan and the mapping, and holds no reference to the
  scan, so `for r in batches(..)?` works as well as `next()`. `Iterator`'s `next` gives
  `Option`, so the error travels inside the item, as in Rust; after an error `next()` gives
  `None`, which the trait allows ("Calling it again after it has answered nothing is allowed").
  `probes/batches_iterator.vx` checks this shape at Vx `d0d9d25d5c98` on both code generators:
  `next()`, `for`, the trait's default `count()`, `None` after the error, and the owned resource
  dropped once. With a GPU tensor in the batch it also runs on Metal and with `VX_METAL=0`, the
  batch moved to the CPU inside the loop.
- `budget` is in bytes (`u64`). There is no "no limit" value: a caller who wants one batch
  calls `collect`.
- `Batches::smallest_budget()` is the cost of the most costly row group: the smallest budget
  that reads the whole scan. It reads no page.
- `Executor` gains `cost(&self, plan, g0, g1) -> u64`, each driver's count below. `next()`
  extends a run while its rows stay below `2^31` and its cost stays within the budget.

## Batches and the drivers

The drivers do not change. `Executor::run(&WorkList, &MappedFile)` already reads whatever row
groups its work list holds, so a batch is a work list made for a run of row groups:

- `ScanPlan::run_of(g0, g1)` (src/scan.vx) gives the plan of the run: the same columns, output
  and filter, the row groups `g0 .. g1`, and `num_rows` the sum of theirs. `work_list` is
  unchanged: given that plan, it walks only the run's chunks. `collect` plans every row group,
  as before. Each row group keeps its index in the file, and its `first_row` is rebased to
  count from the batch's first row. The GPU's page table builds each page's first output row
  from `first_row` (`page_table`, src/exec/gpu.vx), and output row 0 must be the batch's first
  row, so a view that kept the file's row numbers would index past its outputs.
- The CPU driver keeps its per-row-group selections. Two of its buffers now get their room
  when they are made, so `cost` can count them: each row group's selection has room for the
  row group's rows (`select_i32`, `select_f32_bits`), and an output filter column's values have
  room for every row of the run (`filter_rows`). Before, both grew by doubling, and a `Vec`
  that grows holds its old and new buffers at once.
- The GPU driver transfers a view of the whole mapped file once per `run`, so once per batch.
  The view is made from a `*const u8`, which the GPU reads in place: Metal wraps the mapping's
  own pages at each wait, every time, and nothing is copied (`probes/engines/view_per_batch.vx`,
  measured in step 3). What a batch pays is that wrap: over two quiet runs, a round trip took
  1.6 to 3.5 ms over a 64 MiB file against 0.2 to 0.8 ms over 1 KiB, at each wait. It grows with the file, not with the batch. A
  view of only the run's pages would make it grow with the batch instead; that is later work,
  worth measuring on a large file. E1's "later views of the same bytes are copied" is another
  path, a view moved into `transfer`, which `run` does not take.

## Counting a batch

Each driver states what a run of row groups costs it, in one function beside the driver, so
the count and the allocations change together. The table is for `INT32` and `FLOAT` columns, 4
bytes a value, with `R` rows in the run, `O` output columns and `S <= R` selected rows. An
`INT64` or `DOUBLE` column counts 8 bytes a value instead. A `BOOLEAN` output column is a bitmap,
`(S + 7) / 8` bytes, but the CPU decodes it, and holds an output filter column's values, one byte
a value; the CPU's decode scratch counts the widest planned column. An optional column adds,
on the CPU, a validity bitmap of `(S + 7) / 8` bytes to its output and one byte a row to its
decode scratch; the GPU refuses optional columns. A column with a dictionary adds, on the CPU,
4 bytes a row (the indexes) and twice its chunk's bytes (the dictionary and its match table;
16 times for a `BOOLEAN` dictionary, whose entries are bits in the file) to the decode scratch
of each of its chunks, and the largest chunk's scratch counts; the GPU refuses such columns.
A compressed chunk (alpha step A5) adds, on the CPU, its decompressed pages, which the work list
holds for the whole run: its `total_uncompressed_size`, which the page walk enforces as a bound
(DECODE.md, "Snappy compression"). Every compressed chunk of the run counts, not only the
largest. The GPU refuses compressed columns.

| Part | CPU driver | GPU driver |
|---|---|---|
| Output columns | `4 · O · S` | `4 · O · S` |
| Without a filter, `S = R` | as above | as above |
| Filter: the mask or selection | `4 · R` (each row group's selection has room for its rows) | `1 · R` (mask) `+ 4 · R` (block ranks) `+ 4 · S` (rows) `+ 16` for each block of 256 rows (counts and offsets, on the host and the device) |
| Filter column, when it is also output | its values twice while the `Vec` is copied into its tensor: `+ 4 · R` | none: it is gathered like any column |
| Decode scratch | one decoded chunk: `4 ·` the largest chunk's rows | none counted (below) |

`S` is not known before the filter runs, so admission takes `S = R`: the count is an upper
bound, exact when nothing is filtered out. Every GPU tensor has room for at least one value,
so the GPU counts `R` as at least 1. Not counted, and said so in the API: the file mapping
(pages of the file that the system can drop and read again), the footer metadata, which is
held for the whole scan, the batch's page list and the GPU's page table of each column (12
bytes a page, on the host and the device), which grow with the pages, not the values, and are
not known until the pages are walked, and a batch once it is returned, which belongs to the
caller. A host copy made by `to_host()` is the caller's. The counts are
`CpuExecutor::cost` (src/exec/cpu.vx) and `GpuExecutor::cost` (src/exec/gpu.vx).

The cut at `2^31 - 1` rows (`i32` lengths, FRICTION F3; GPU indices, ENGINES.md R8) applies
to every batch, with or without a budget: a run never holds more rows than that.
[cuDF](references/cudf.md#11-what-vinyl-can-adopt) cuts its output chunks at the same limit.

## Failures

Taken from Hardwood's read pipeline (`_designs/READ_PIPELINE.md`, "Failures", at `be02397a`;
[hardwood.md](references/hardwood.md)):

1. **One failure point.** The caller gets every batch before the failure, then the failure,
   then `None`. No batch holds rows past a failure.
2. **A failure belongs to its batch.** A malformed page fails the `next()` whose run holds its
   row group, with its offset, column and page as today. `OverBudget` fails the `next()` that
   reaches the row group that does not fit.
3. **Work ahead of the caller fails quietly.** With one batch in flight there is no such work
   yet. A prefetch, if one is added, keeps its failure until the caller reaches that batch, and
   drops it if the caller stops first.

A caller that stops early never sees a failure past where it stopped. A caller that needs the
whole scan to succeed or nothing calls `collect`, which walks every page before decoding any.

Polars and cuDF appear to behave the same way, though neither states the contract, and this is
read from their pipelines' shape rather than checked case by case in their source. Polars
reads a row group's page headers when it decodes that row group
([polars.md §8](references/polars.md#8-parallelism-and-memory)). cuDF parses the headers of a
pass of row groups before decoding it, so an error would come at the first chunk of its pass
([cudf.md §8](references/cudf.md#8-parallelism-and-memory)).

## Over budget

`OverBudget` is a new `ErrorKind` (code 9): the request was valid and the file is well formed,
but one row group needs more than the budget. Its offset is the row group's first planned
chunk. Its reason is a fixed text, as every `ParseError`'s is, so it cannot hold the bytes the
row group needs; `smallest_budget()` gives the budget that reads the whole scan, and the caller
can retry with it. It is neither `Unsupported` nor `Malformed`; Polars keeps it apart for the
same reason (`WouldOverAllocate`, [polars.md §2](references/polars.md#2-errors)).

Like a malformed page, it comes from the `next()` that reaches the row group, not from
`batches()`. The cost needs only the metadata, so a caller that wants to refuse up front can
compare the budget with `smallest_budget()`.

A row group of `2^31` rows or more fits no batch by its rows. When its cost is within the
budget, it is run alone, and the driver refuses it as `Unsupported`, as `collect` does.

Splitting a row group into row ranges (cuDF's output chunks, which skip into a page and stop
after its last row) would remove most refusals for flat columns. It is later work, not needed
for milestone 1's fixtures.

## Taken from other readers

| Idea | From | Here |
|---|---|---|
| Admit row groups by size, in order | Polars' byte semaphore; cuDF's pass | Packing by decoded size |
| One limit, divided between input, decompression and output | cuDF's three limits | One `budget`. Input is mapped; decompressed pages count since alpha step A5 |
| Output below `2^31` rows | cuDF | The per-batch row cut |
| Budget refusal as its own error | Polars' `WouldOverAllocate` | `OverBudget` |
| One failure point, at the first row the failed work served; work ahead fails quietly | Hardwood's read pipeline | [Failures](#failures) |
| Chunked tests: concatenate, compare with one read, sweep small limits | cuDF's `parquet_chunked_reader_test.cu` ([cudf.md §10](references/cudf.md#10-testing)) | The tests below |

Not taken: running an oversized row group alone (see above); counting compressed bytes; a
prefetch window or several batches in flight before they are measured; unordered delivery.

## Tests

- **Concatenation:** for every fixture in scope, every projection and filter of
  `tests/vx/collect.vx`, and budgets from the smallest that admits the largest row group up to
  one that admits the whole file: the batches, concatenated, equal `collect`'s batch bit for
  bit. `multi_page_groups.parquet` (four row groups) gives runs of one to four.
- **Packing:** the number of batches and the row groups in each, for chosen budgets: each
  batch is the longest run that fits.
- **Refusal:** a budget below one row group's cost gives `OverBudget` at that row group, after
  the batches before it, and `None` after it.
- **Failure point:** a file whose last row group has a malformed page gives every earlier batch,
  equal to the matching rows of a good file, then the page's error with its offset, then
  `None`. `collect` on the same file fails before any value is decoded. A caller that stops
  before the bad row group sees no error. No malformed fixture has more than one row group
  today (`fixtures/generated/malformed/`); the file is a new variant in
  `scripts/parquet_fixture_variants.py`: `multi_page_groups.parquet` with the first page header
  of its last row group cut short.
- **GPU:** the same tests in `tests/gpu/`, on Metal (launches predicted per batch) and with
  `VX_METAL=0`.
- **The count:** that each driver's cost function bounds its real allocations. How to measure
  them is an open question below.

## Order of work

1. Done: `ScanPlan::run_of`, a plan for a run of row groups, with `first_row` rebased.
   `collect` and the drivers are unchanged. `tests/vx/runs.vx` (CPU) and
   `tests/gpu/runs_gpu.vx` (Apple GPU) run every single row group and every longer run of the
   four fixtures, for four scans (two projections, a filter-only column, an output filter
   column): the single runs' batches, concatenated, are `collect`'s, bit for bit, and a longer
   run's batch is the matching slice of its rows. With `first_row` left at the file's row
   numbers, the GPU test fails on its values, on Metal and with `VX_METAL=0`.
2. Done: `batches`, `Executor::cost` for both drivers, `smallest_budget` and `OverBudget`.
   `tests/vx/batches.vx` checks on the CPU: concatenation against `collect` for four scans on
   every fixture over a sweep of budgets (the smallest, the cost of each run from row group 0,
   those plus one byte, and one that admits everything); packing, with the batch counts that
   each budget must give on `multi_page_groups.parquet` (4, 2, 2 and 1); `OverBudget` one byte
   below the smallest budget; a `for` loop. The failure point is checked through a test driver
   that wraps the CPU driver: row group 2 over the budget, or failing in the driver, gives row
   groups 0 and 1, correct, then the error, then `None`. The real malformed-page fixture still
   needs the new variant above, which needs pyarrow to generate.
3. Done: `tests/gpu/batches_gpu.vx` checks the GPU driver's batches against the CPU's
   `collect`, bit for bit: concatenation for four scans on every fixture over a sweep of the
   GPU's budgets, packing by `GpuExecutor::cost` (4, 2, 2 and 1 batches on
   `multi_page_groups`), `OverBudget` one byte below the smallest budget, and a `for` loop. It
   predicts each batch's launches (one for each output column, three more with a filter): 473,
   all confirmed on Metal. The failure point does not depend on the driver, so the CPU test
   covers it. The transfer of the file per batch copies nothing (above).
4. Done: this file's status, ENGINES.md (the trait, step 4, the evidence, and E1's view of the
   file, rechecked), TODO.md ("Preserve row order", "Define owning column batches", `batches`,
   with the open follow-ups), and DECODE.md's memory row.

## Open questions

- **Checking the count:** Vx reports peak memory for the compiler's phases
  (`VX_PIPELINE_PHASES`), not for a running program. A test needs the program's own peak, for
  example `getrusage`'s maximum resident size through FFI, which also counts the mapping.
- **Arrow C export,** also in ENGINES.md step 4, is left to its own note: it does not depend on
  how batches are cut.
