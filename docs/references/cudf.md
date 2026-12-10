# cuDF

The GPU DataFrame library of RAPIDS, in C++ and CUDA (`libcudf`) with a Python layer. Its Parquet
reader decodes pages on NVIDIA GPUs. Polars' GPU engine is `cudf_polars`, in the same repository:
it translates a Polars plan into libcudf calls, so `polars-parquet` has no GPU path of its own
([polars.md](polars.md)). These notes are about what carries over to Vinyl's Apple GPU driver
(`exec::gpu`, [ENGINES.md](../ENGINES.md)).

- **Source:** `github.com/rapidsai/cudf`, read at `5f02c053` (2026-11-30, version 27.02.00). Only
  the Parquet read paths were read:
  - `cpp/src/io/parquet/reader_impl*.{cpp,cu}`: the reader's passes, subpasses and output chunks.
  - `cpp/src/io/parquet/page_hdr.cu`: page headers, parsed on the GPU.
  - `cpp/src/io/parquet/decode_fixed.cu`, `page_decode.cuh`: fixed-width page decode.
  - `cpp/src/io/parquet/hybrid_scan/`, `cpp/include/cudf/io/experimental/hybrid_scan.hpp`: the
    two-pass reader for selective filters.
  - `cpp/src/io/parquet/io_utils/parquet_io_utils.cpp`: reading chunk bytes into device memory.
  - `cpp/src/io/comp/decompression.cpp`: host and device decompression.
  - `python/cudf_polars/cudf_polars/`: `callback.py`, `dsl/translate.py`, `dsl/ir.py`,
    `utils/config.py`.
  - `cpp/tests/io/parquet_*`: the tests.
- **Where the design lives:** in code comments and the API documentation of
  `hybrid_scan.hpp`. The section headings name the files.
- **Hardware:** read only. Nothing was run; this machine has no NVIDIA GPU.
- **TODO links:** each section names the [TODO](../TODO.md) items it informs. Section 11 lists
  what Vinyl can adopt.

## 1. Untrusted input

Sources: `io_utils/parquet_io_utils.cpp`, `page_hdr.cu`, `parquet_gpu.hpp`.

- A chunk's byte range is checked against the file size before it is read ("Byte range exceeds
  datasource size").
- The page-header kernel flags a header that runs past its chunk (`DATA_STREAM_OVERRUN`), an
  unknown page type (`INVALID_PAGE_TYPE`), an unsupported encoding and an unparsable header
  (`INVALID_PAGE_HEADER`). The decode kernels flag level and data stream overruns, bad
  dictionary widths and bad delta parameters (`decode_error` in `parquet_gpu.hpp`, 13 flags).
- Each chunk buffer is padded to a multiple of 8 bytes, and the padding is zeroed, so a kernel
  that reads a whole word at the end of a chunk reads zeros, not another allocation.
- One read of the whole file is limited to 2^31 - 1 rows (`size_type` is `int32`); a larger file
  needs the chunked reader (section 8). This is Vinyl's R8, for the same reason.

## 2. Errors

Sources: `reader_impl.cpp`, `page_hdr.cu`, `page_decode.cuh`.

A kernel cannot throw. Each page keeps an error code in its decode state. At the end of the
kernel, thread 0 of the page ORs it into one shared word (`kernel_error`). The host reads that
word once after all decode kernels have run, and fails with "Parquet data decode failed with
code(s) ..." and the names of the flags.

So an error says *what* went wrong, but not in which page, column or byte. Every kernel runs to
the end first, and two pages with different faults give one combined message.

## 3. Metadata and the footer

Sources: `compact_protocol_reader.cpp`, `reader_impl_helpers.cpp`.

The footer is parsed on the host, in C++, into `FileMetaData`. The GPU gets only what each chunk
needs (`ColumnChunkDesc`). The hybrid scan reads the footer once and lets several readers share
it, one per range of row groups.

## 4. Scan planning

Sources: `predicate_pushdown.cpp`, `hybrid_scan.hpp`, `reader_impl.cpp` (`finalize_output`).

**The main reader** (`read_parquet`) prunes row groups with statistics and bloom filters, then
decodes *every* row of every remaining column, filter columns included. Only then does it
evaluate the filter expression over the decoded table (`compute_column`, or a JIT-compiled
kernel) and copy the surviving rows out (`apply_mask`). Columns that only the filter uses are
dropped from the output. Until the filter runs, the decoded columns are counted as temporary
memory.

**The hybrid scan** (experimental, `hybrid_scan_reader`) is built for selective filters. It
works in steps that the caller drives:

1. Prune row groups: by byte range, statistics, dictionary pages, bloom filters.
2. Build a row mask: one `BOOL8` per row of the remaining row groups. It starts all true, or
   true only where the page index statistics allow.
3. Decode the filter columns. The mask can also prune whole pages first (`use_data_page_mask`),
   so a page with no surviving row is neither decompressed nor decoded. The filter then updates
   the mask.
4. Decode the payload columns, pruning pages by the final mask, and keep only the masked rows.

The decision "does any row of this page survive" is a range query on the mask. The hybrid scan
answers it with a tree of OR levels over the mask, whose level 0 is the mask itself
(`page_index_filter_utils.cu`).

Vinyl's CPU driver already has the hybrid shape: the filter column first, then output columns
at the selected rows ([DECODE.md](../DECODE.md)).

## 5. Decode

Sources: `decode_fixed.cu`, `page_hdr.cu`, `reader_impl_preprocess*.cu`.

### Page headers: on the GPU, one chunk per warp

Without an offset index, `discover_page_headers_kernel` first finds where each page starts. It
gives each column chunk one warp, and lane 0 of the warp walks the chunk's page headers in
order: a header must be parsed to find the next one. That step is parallel only across chunks.
With an offset index, the starts are known and discovery is skipped
(`decode_page_headers_with_pgidx`). Then every header is decoded on its own, one thread per page
(`decode_page_headers_from_page_data`).

Each page gets a `kernel_mask` bit (fixed width, dictionary, string, boolean, nested, list, byte
stream split, delta...) from its column and encoding.

### Values: one thread block per page

`decode_page_data` launches one kernel per kind of page that the subpass holds. The grid has one
block for each page of the subpass, and a block whose page is of another kind, or is pruned,
returns at once. The fixed-width, boolean and string kernels launch with 128 threads per block
(`__launch_bounds__(128, 8)`).

Inside a page, the block works in batches of 256 values (twice the block size, the "rolling
buffer"). For each batch it decodes definition levels, if there are any, into the positions of
the non-null values, then each thread writes one value: thread `t` takes values `t`, `t + 128`
and so on.

- **No nulls, no lists** (`copy_mode::DIRECT`): value `i` of the page goes to output row
  `page_first_row + i`. No levels and no prefix sum.
- **Nulls or lists** (`copy_mode::INDIRECT`): a block-wide prefix sum over the levels finds
  where each non-null value goes (`nz_idx`).

Output columns are allocated at their final size before decode (`allocate_columns`), and each
page writes straight into its rows. There is no per-page buffer and no copy after decode.

## 6. Compression

Sources: `comp/decompression.cpp`, `comp/common_internal.hpp`.

Decompression runs on the GPU by default (nvCOMP, or cuDF's own kernels). The environment
variable `LIBCUDF_HOST_DECOMPRESSION` selects:

- `OFF` (default): GPU only.
- `ON`: host only, on a thread pool.
- `AUTO`: host when there are fewer than 128 buffers (`LIBCUDF_HOST_DECOMPRESSION_THRESHOLD`),
  where a GPU launch costs more than it saves.
- `HYBRID`: buffers sorted largest first; the first share goes to the host, the rest to the
  GPU, at once on two streams. The split uses an assumed throughput ratio of 32 between all CPU
  cores and one GPU block (`LIBCUDF_HOST_DECOMPRESSION_RATIO`).

Decompression memory belongs to the subpass (section 8).

## 7. I/O

Sources: `io_utils/parquet_io_utils.cpp`, `reader_impl_preprocess_utils.cu`.

`fetch_byte_ranges_to_device_async` allocates one device buffer per file for all the chunks of a
pass, back to back, padded (section 1). Byte ranges that touch are merged into one read. A read
goes straight to device memory when the data source prefers it for that size
(`is_device_read_preferred`), and through a host buffer and a copy otherwise. Chunks are reached
by pointer into that buffer.

On a discrete GPU, the bytes must be copied to device memory somewhere. On Apple's unified
memory, Vinyl measured that one page-aligned view of the mapped file is transferred with no copy
(ENGINES.md, E1), so this step goes away.

## 8. Parallelism and memory

Sources: `reader_impl_chunking.{hpp,cu}`, `include/cudf/io/parquet.hpp`
(`chunked_parquet_reader`), `cudf_polars/utils/config.py`.

The chunked reader has three nested levels:

| Level | What it holds | Limit |
|---|---|---|
| Pass | row groups read in compressed form | `pass_read_limit`: compressed plus decompressed bytes. A hint: a row group that does not fit is read alone |
| Subpass | the pages of a pass that are decompressed at one time | what is left of `pass_read_limit`, but at least 200 MB, "to keep the GPU busy" |
| Output chunk | the rows returned by one `read_chunk()` | `chunk_read_limit`: output bytes, split at row boundaries from cumulative page sizes. With a limit set, also below 2^31 rows |

`0` means no limit for either. Output chunks are cut at rows, not at pages. A page that spans
two output chunks is processed in each, skipping the rows before the chunk
(`skip_ahead_in_decoding`) and stopping after its last row.

`cudf_polars` turns the chunked reader on by default, with both limits 0.

## 9. Quirks of real-world files

From comments in the decode paths:

- Some V2 files encode levels although the column has no levels (`level_bits == 0`). cuDF
  handles V2 level sections separately so that they are skipped.
- List rows can span pages. Only lists need the "row starts in an earlier page" handling; flat
  columns assume a page starts a row.

## 10. Testing

Sources: `cpp/tests/io/parquet_*` (about 21,000 lines).

- The chunked reader's tests (34 in `parquet_chunked_reader_test.cu`) read a file in chunks,
  concatenate the chunks, and compare the result with one full read. They run over many
  `chunk_read_limit` and `pass_read_limit` values, including tiny ones, and some also check the
  number of chunks.
- Malformed input gets few tests (for example `CorruptPlainStringLengthThrows`).

## 11. What Vinyl can adopt

Ordered by the step of [ENGINES.md](../ENGINES.md#order-of-work) each one helps, earliest first.

| Idea | From | Vinyl step | Fit |
|---|---|---|---|
| Page headers parsed once, before any kernel; each page gets a kind | `page_hdr.cu` | 3a: `WorkList` on the host | **Adopt the shape, keep it on the host.** cuDF parses headers on the GPU, but without an offset index one lane walks each chunk in order. On unified memory, Vinyl's host walk (`pages_of`) is as parallel, needs no copy, and keeps errors located. Record each span's kind (physical type and encoding) in `PageSpan` for the kernels to switch on |
| One kernel launch per page kind; a block returns at once if its page is not its kind | `decode_fixed.cu` | 3c: kernels | **Adopt when there is a second kind.** Milestone 1 has one: `PLAIN` INT32 and FLOAT are both 4-byte words (`plain_u32_at`), so one kernel serves both |
| One threadgroup per page; thread `t` takes values `t`, `t + n`, ... | `decode_fixed.cu` | 3c: decode | **Not possible in Vx today.** A threadgroup writing from its page's first value writes at an index read from a tensor, which Vx's race check refuses (E6032, FRICTION F19, [Vx#3450](https://github.com/vx-lang/Vx/issues/3450)). Vinyl keeps one lane per output row; the lane finds its page by a binary search over the spans' first values (ENGINES.md R9, `probes/engines/row_per_lane.vx`). Revisit when Vx can prove such writes disjoint ([Vx#3562](https://github.com/vx-lang/Vx/issues/3562)) |
| `DIRECT` copy: value `i` of a page goes to row `first_value + i` | `decode_fixed.cu` | 3c: decode | **Adopt, read the other way.** The lane of row `r` reads value `r - first_value` of its page. It is the flat `PLAIN` case, which is all of milestone 1. Nulls (milestone 2) need a prefix sum over levels |
| Outputs allocated at final size; pages write their rows in place | `allocate_columns` | 3c, 3d | **Already Vinyl's CPU design.** `gather_column` writes into a tensor of its final length; do the same in device memory |
| Filter columns first, a row mask, prune pages, then payload | `hybrid_scan` | 3c: filter and gather | **Adopt; it is Vinyl's plan already.** On the GPU: a `u8` mask from the comparison kernel, a prefix sum, then each selected-row slot searches the prefix sums for its row (a scatter by prefix sum is E6032, R9), then gather. Page pruning for the payload is "any true in the span"; one reduction per threadgroup is enough for milestone 1, without the OR tree |
| Errors as one word that every page ORs into, read after the kernels | `kernel_error` | 3c, and every later encoding | **Adopt the mechanism, not the loss of location.** Keep one error word *per page* (span index and code), so the host can turn the first failure into a `ParseError` with the chunk's offset. For `PLAIN`, the host walk already checks every span, so the kernel cannot fail |
| Chunk buffers padded and zeroed past the end | `parquet_io_utils.cpp` | 3b | **Note, do not rely on it.** A view of the mapped file ends at a page boundary of the mapping, not at a padded chunk end. Vinyl's kernels read only inside their spans |
| Three limits: input pass, decompression subpass, output chunk | `reader_impl_chunking` | 4: `batches(engine, memory_budget)` | **Adopt the split, under one budget.** Vinyl's budget is one number in the API. Divide it between input (mapped, so mostly free on unified memory), decompression scratch (milestone 3) and output. Like Polars and cuDF, admit an oversized row group alone, and report that it exceeded the budget |
| Output chunks below 2^31 rows | `reader_impl_preprocess.cu` | 4, and R8 | **Adopt.** The same limit as Vinyl's `i32` tensors. `batches` must cut there even with no budget |
| Chunked tests: concatenate the chunks, compare with one read, sweep tiny limits | `parquet_chunked_reader_test.cu` | 4: tests of `batches` | **Adopt.** Add it to the reference tests: `batches` with budgets from one page up, against `collect` |
| Host decompression below 128 buffers; hybrid split by a cost ratio | `comp/decompression.cpp` | Milestone 3; `Auto` | **Evidence for milestone 3.** Metal has no nvCOMP. Start with host decompression into shared memory, which the GPU reads with no copy, and measure whether GPU codecs pay off. The 128 and 32 are NVIDIA numbers, not constants to copy |

## 12. What not to copy

- **Silent fallback.** `cudf_polars` translates the whole plan first. If any part is
  unsupported, the whole query runs on the CPU, and the user is told only with
  `POLARS_VERBOSE=1`; `raise_on_fail=True` makes it an error. The translation checks the plan's
  shape (scan type, options, expressions), not the file. A file whose encoding libcudf cannot
  decode fails at run time, with no fallback. Vinyl's `explain(engine)` and forced GPU mode
  must say, before reading, which columns the GPU refuses and why, as `collect` already does on
  the CPU (`plan` refuses before any page is read).
- **Errors without location** (section 2).
- **Decoding every row before the filter** in the main reader. The hybrid scan exists because
  this is slow for selective filters; Vinyl starts from the hybrid shape.
- **Page headers on the GPU.** Worth it with discrete memory and many chunks; not on unified
  memory, where the host walk costs no copy and reports offsets.
- **Environment variables as the tuning interface** (`LIBCUDF_HOST_DECOMPRESSION*`,
  `CUDF_POLARS__PARQUET_OPTIONS__*`). Vinyl's limits belong in the scan API.
- **Query-engine machinery:** JIT-compiled filter expressions, deletion vectors, bloom filters,
  multi-file metadata sharing. Later milestones, if ever.

## Benchmarks

Not run: this machine has no NVIDIA GPU. The useful comparison is with Vinyl's own CPU driver
on the same Mac (`Auto`, experiment E3 in ENGINES.md), not with cuDF on other hardware.
