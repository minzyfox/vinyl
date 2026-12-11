# Data-read benchmarks (milestone 1)

How fast Vinyl reads column data, next to pyarrow and Polars, on the scope of milestone 1. The
footer alone is measured in [THRIFT.md](THRIFT.md#measurements).

## Setup

- **File:** `scripts/generate-scan-file.py`, 1,000,665,547 bytes: 125,000,000 rows of two required
  columns, `id` INT32 (the row number) and `value` FLOAT (spread evenly over [0, 100)), PLAIN,
  uncompressed, V1 pages, in 16 row groups of 8,000,000 rows. Not kept in the repository.
- **Scans:** `full` (both columns), `id` (one column), `lt1` (both columns where `value < 1`,
  1,249,999 rows) and `lt50` (both columns where `value < 50`, 62,499,999 rows).
- **Readers:**
  - pyarrow 26.0.1 `read_table(columns=, filters=)`, with its default threads and with
    `use_threads=False` (`pyarrow1`);
  - Polars 2.2.0 `scan_parquet(..).filter(..).select(..).collect()`, with its default threads
    and with `POLARS_MAX_THREADS=1` (`polars1`);
  - Vinyl at Vx `c764af261852` (`-O3`): the CPU driver and the Apple GPU driver, each through
    `collect` and through `batches` with a budget of 256 MiB.

  Vinyl's CPU driver runs on one thread.
- **Run:** `benchmarks/scan_report.sh <file>` runs every reader on every scan, one scan per
  process, after reading the file once so that it is in the page cache. Each process runs the
  scan six times. The first run is reported apart (Vinyl's GPU compiles its kernels then), and
  the time is the median of the other five. Every reader must give the same rows and checksum
  (the rows, the sum of `id`, the wrapping sum of the bits of `value`), or the script fails.
- **Machine:** Apple M2 Pro (Mac14,9: 6 performance and 4 efficiency cores, 16-core GPU), 16 GB,
  2026-12-02. Vinyl's CPU rows were measured again on 2026-12-03, after the filter change below,
  in a full run of the script; the other readers' times in that run were within the spread of
  this table (Polars on one thread: 278, 102, 190 and 312 ms).

## Results

Median of 5 runs, in milliseconds. A GPU time ends with the batch in GPU memory; `collect`'s copy
to CPU memory (`to_host`) is given apart. All readers agree on every scan.

| Reader | full | id | lt1 | lt50 |
|---|---|---|---|---|
| pyarrow | 707 | 139 | 149 | 408 |
| pyarrow, 1 thread | 422 | 108 | 165 | 709 |
| Polars | 139 | 98 | 90 | 132 |
| Polars, 1 thread | 227 | 136 | 193 | 312 |
| Vinyl CPU `collect` (1 thread) | 223 | 110 | 286 | 336 |
| Vinyl CPU `batches` | 212 | 106 | 283 | 339 |
| Vinyl GPU `collect` | 205 (+140 `to_host`) | 102 (+65) | 186 (+3) | 293 (+67) |
| Vinyl GPU `batches` | 317 | 125 | 1,123 | 1,151 |

Time to the first batch with `batches`: 18 to 47 ms on the CPU and 60 to 81 ms on the GPU, against
106 to 339 ms for the whole scan. The CPU makes 3 to 15 batches and the GPU 2 to 15, by scan.

First runs (not in the table): Vinyl's GPU `collect` takes 650 to 930 ms the first time, its
kernels' first use; the CPU's first `collect` of `full` takes 468 ms against 221, as the output's
memory is first touched.

## What it shows

- **Unfiltered reads on the CPU:** Vinyl on one thread is as fast as Polars on one thread (221
  against 227 ms for `full`, 110 against 136 for `id`), and faster than pyarrow. Polars with its
  threads is 1.6 times faster on `full`; Vinyl has no threads yet (`tasks` across chunks).
- **Filtered reads on the CPU:** 286 ms for `lt1` against 193 for Polars on one thread, and 336
  against 312 for `lt50`; they were 436 and 515. `lt50` varies more than the others between
  processes: 336 to 381 ms over seven runs of the same build, where `lt1` stayed at 283 to 292
  and `full` at 222 to 225. The comparison was the cost: the bit-level FLOAT
  comparison written for Metal (F6, `f32_bits_matches`), with the operator chosen at each value,
  took 365 ms over 128,000,000 values where the hardware `<` takes 61
  (`probes/filter_select.vx`); about a third of that was the call that Vx's linkage kept from
  being inlined (FRICTION.md, F23). The CPU driver now compares integer keys against a range prepared
  once per scan (DECODE.md, step 2): 93 ms, with the same answers and still no floating-point
  operation. Timed inside the driver before the change, `lt1` spent 87 ms decoding `value`, 241
  selecting, and 97 decoding and gathering `id`.
- **What is left on `lt1`:** both columns were decoded whole, about 85 ms each, though only
  1% of `id` is kept. Polars on one thread spends 190 ms in all. Reading only the selected rows
  of `id` from its PLAIN pages, as the GPU does, is now done (see "Decoding only the selected
  rows" below); this table has not been measured again since. Comparing `value` as it is decoded
  rather than after is the next step (TODO.md).
- **The GPU wins on filters with `collect`:** 186 ms for `lt1` against 286 on Vinyl's CPU, and
  293 against 336 for `lt50`, before `to_host`. Its kernel kept `f32_bits_matches`: the operator is
  the same in every lane, and the key range measured slower there.
- **The GPU's `batches` are slow with a filter:** 1,123 ms for `lt1` in 15 batches against 186
  for one `collect`. Each batch transfers a view of the whole 1 GB file, and Metal wraps all of
  its pages at every wait (FRICTION.md, I4; `probes/engines/view_per_batch.vx` measured 1.5 to 3
  ms per wait over 64 MiB). With a filter a batch waits several times, so the wraps add up. A view
  of only the batch's pages would make this cost follow the batch, not the file.
- **pyarrow is slower with its threads than without on `full` and `lt50`.** Not looked into; it is
  pyarrow's default.

## Decoding only the selected rows

`benchmarks/selective_decode.vx` times the CPU driver's two ways to decode an output column under
a filter (DECODE.md, "Decoding only the selected rows"), and the choice `CpuExecutor` makes.

- **File:** `scripts/generate-selective-file.py`, 351,309,018 bytes: 16,000,000 rows in 16 row
  groups, uncompressed V1 pages of pyarrow's default size. A filter column `key` (INT32, PLAIN,
  a hash of the row number mod 100,000) and one output column of each kind of page.
- **Scans:** `select [column] where key < k`, for 12 values of `k`, which keep k / 100,000 of
  the rows. The filter column is not output, so it is decoded the same way in each; it takes
  about 27 ms, which is most of the time at the lowest selectivities.
- **Run:** one warm-up, then the median of 5 `collect`s in each way, one process. The three ways
  must give the same rows, nulls and values, or the program stops. Apple M2 Pro, Vx
  `375390d4b6d8`, 2026-12-11. An earlier run, before the threshold for dictionary indexes was
  set, gave the first two ways within 2 to 5 ms of this table.

Median times in milliseconds, by the fraction of rows selected. Bold marks the faster of the
first two ways; "chosen" is `CpuExecutor`:

| Column, way | 0.001% | 0.01% | 0.1% | 1% | 2% | 5% | 10% | 20% | 30% | 50% | 75% | 100% |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `plain` (INT64, PLAIN), every row | 44 | 44 | 47 | 45 | 45 | 46 | 46 | 50 | 48 | **54** | **65** | **78** |
| `plain` (INT64, PLAIN), selected rows | **28** | **28** | **32** | **35** | **36** | **40** | **41** | **45** | **48** | 59 | 78 | 97 |
| `plain` (INT64, PLAIN), chosen | 28 | 28 | 31 | 35 | 36 | 40 | 42 | 45 | 48 | 53 | 66 | 80 |
| `opt` (DOUBLE, optional, PLAIN), every row | 100 | 100 | 100 | 101 | 102 | 104 | 106 | 110 | 114 | **126** | **147** | **163** |
| `opt` (DOUBLE, optional, PLAIN), selected rows | **49** | **62** | **74** | **78** | **80** | **88** | **95** | **102** | **111** | 135 | 168 | 192 |
| `opt` (DOUBLE, optional, PLAIN), chosen | 49 | 62 | 73 | 79 | 81 | 89 | 93 | 102 | 115 | 126 | 146 | 164 |
| `dict` (INT32, dictionary), every row | 92 | 94 | 93 | 95 | 94 | 94 | 96 | 95 | 97 | 101 | **113** | **125** |
| `dict` (INT32, dictionary), selected rows | **51** | **51** | **52** | **52** | **53** | **55** | **58** | **65** | **71** | **87** | 114 | 139 |
| `dict` (INT32, dictionary), chosen | 51 | 52 | 52 | 51 | 54 | 57 | 58 | 66 | 71 | 96 | 114 | 126 |
| `optdict` (INT64, optional, dictionary), every row | 143 | 144 | 142 | 146 | 147 | 148 | 149 | 155 | 157 | 169 | **188** | **211** |
| `optdict` (INT64, optional, dictionary), selected rows | **73** | **82** | **88** | **92** | **95** | **101** | **109** | **122** | **134** | **162** | 206 | 236 |
| `optdict` (INT64, optional, dictionary), chosen | 70 | 83 | 90 | 93 | 94 | 101 | 109 | 121 | 135 | 166 | 188 | 210 |

What it shows:

- **Decoding only the selected rows pays well past the sparse end.** For PLAIN pages the two
  ways are equal at about 30% of the rows: below that, the gather after a full decode costs more
  than reading each selected value at its rank. For dictionary indexes they are equal between 50
  and 75%, as a full decode looks up every row in the dictionary. Above those points the
  selective way is up to 25% slower, from its per-row ranks.
- **At 1% and below, the selective way saves 41 to 54 ms** for the dictionary columns (up to
  half their time), 23 to 51 ms for `opt`, and 10 to 16 ms for `plain`.
- **The choice is within 4 ms of the faster way, except next to a threshold.** `CpuExecutor`
  decodes only the selected rows at up to 25% for a chunk of PLAIN pages and 50% for one of
  dictionary indexes. At 50% the row groups of `dict` fall on both sides of its threshold, and
  the choice takes 96 ms against 87.
- **Not measured here:** BOOLEAN columns, which the chosen way decodes whole when their pages
  are PLAIN (DECODE.md), and a filter column that is also output, decoded whole either way.

## Memory

Peak resident memory above what each process held before its first run, in MiB:

| Reader | full | id | lt1 | lt50 |
|---|---|---|---|---|
| pyarrow | 3,186 | 1,875 | 1,188 | 2,337 |
| Polars | 1,929 | 975 | 546 | 992 |
| Polars, 1 thread | 1,919 | 964 | 164 | 968 |
| Vinyl CPU `collect` | 1,939 | 985 | 1,084 | 1,995 |
| Vinyl CPU `batches` | 1,389 | 771 | 1,048 | 1,151 |
| Vinyl GPU `collect` | 2,390 | 1,435 | 1,412 | 2,114 |
| Vinyl GPU `batches` | 780 | 813 | 368 | 434 |

These are not yet comparable, and are kept for the record:

- Vinyl maps the file, so the pages it reads count as resident; on the CPU that is most of the
  1 GB file whatever the budget. The GPU's `batches` stay below the file's size, so the pages the
  GPU reads seem not to count. pyarrow and Polars read into their own buffers.
- The peak is the highest point over six runs, after the allocator has had five runs to keep
  memory it does not give back.
- So the CPU `batches` at 1,389 MiB for a 256 MiB budget is the mapping, the batch and the
  allocator together, and does not show whether `cost()` bounds the working memory. Checking that
  is the open TODO item "Check the count against the program's real peak memory".

## Follow-ups

In [TODO.md](TODO.md), under "Set up repeatable small-file and large-scan benchmarks":

- Done: the CPU filter, traced to the comparison and made 1.5 times faster end to end.
- The CPU's filtered reads past the comparison: compare the filter column as it is decoded.
  Reading only the selected rows of an output column is done (below); the table above is to be
  measured again with it.
- The GPU's view of only a batch's pages, measured with these scans (FRICTION.md, I4).
- Memory that can be compared: the working memory apart from the mapping, or every reader's peak
  under the same conditions.
- CPU threads (`tasks` across chunks), then the same table.
