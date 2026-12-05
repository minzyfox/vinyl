# Polars

A DataFrame library in Rust with a Python API. Its Parquet reader is `polars-parquet` (a fork of
`parquet2`, now Polars' own), driven by the streaming engine's Parquet source in `polars-stream`.
It reads flat and nested schemas, most encodings, and Snappy, GZIP, LZ4, Zstd and Brotli. Unlike
Hardwood, the reader is one part of a query engine: projection, predicates and slices arrive from
the query plan.

- **Source:** `github.com/pola-rs/polars`, read at `4ba28fb5` (2026-11-27, workspace version
  0.55.1). Only the Parquet paths were read:
  - `crates/polars-parquet/src/parquet/`: footer, Thrift, page reader, codecs.
  - `crates/polars-parquet/src/arrow/read/`: decode into Arrow arrays, filters, predicates.
  - `crates/polars-stream/src/nodes/io_sources/parquet/`: the scan (planning, prefetch, decode).
  - `crates/polars-stream/src/nodes/io_sources/shared/pipeline_budget.rs`: the memory window.
  - `crates/polars-io/src/utils/byte_source.rs`: local and cloud input.
  - `py-polars/tests/unit/io/test_parquet.py`: the tests.
- **Where the design lives:** in code comments. There are no design documents like Hardwood's
  `_designs/`. The section headings below name the file each point comes from.
- **TODO links:** each section names the [TODO](../TODO.md) items it informs. Section 11 lists
  what Vinyl can adopt.

## 1. Untrusted input

Sources: `parquet/handwritten_thrift/parquet_thrift.rs`, `parquet/read/page/reader.rs`,
`parquet/page/mod.rs`, `parquet/read/compression.rs`.

Polars checks less than Hardwood or Vinyl. It trusts the file more, which is reasonable for a
library that mostly reads files its users wrote. These are the checks it makes and the ones it
leaves out:

| Case | Polars | Vinyl today |
|---|---|---|
| Binary length in the footer | Bounded by the slice that remains (`buf.get(..len)`) | Same, before allocating |
| List count in the footer | Read as a varint and cast to `i32` with `as`. `Vec::with_capacity(count)` runs before any element is read, with no check against the bytes that remain | Bounded by the bytes that remain, refused above `i32::MAX` |
| Varint length | No limit. Bits past 64 are shifted away (`wrapping_shl`), so an overlong varint decodes to a wrong value | Refused past 5 or 10 bytes |
| Skip depth | 64 | 64 |
| Page size | `max_page_size` is checked against `compressed_page_size`, but every caller in the scan passes `usize::MAX` | Not yet reached |
| Page past its chunk | Error ("The page header reported the wrong page size") | Not yet reached |
| Declared uncompressed size | Allocated as declared. No codec-expansion bound | Planned in milestone 3 (Hardwood's table) |
| `PLAIN` page longer than `num_values` values | The excess is cut off silently (`split_plain_buffer_values`) | Not yet reached. Hardwood treats it as malformed |
| `PLAIN` page shorter than `num_values` values | Error when the bytes are not a whole number of values ("Page content does not align") | Not yet reached |
| Dictionary index | Checked against the dictionary's length | Milestone 2 |
| Page CRC | Not checked | Not planned |

**For Vinyl:** keep the Hardwood and THRIFT.md rules. Polars' gaps are a list of cases to test,
not ones to copy.

## 2. Errors

Source: `parquet/error.rs`.

One enum, `ParquetError`, with six variants: `OutOfSpec` (malformed), `FeatureNotSupported`,
`FeatureNotActive` (a codec compiled out), `InvalidParameter` (writer misuse), `WouldOverAllocate`
and `Encryption`. Each variant carries only a message string: no offset, column, row group or page.
Column names are added higher up, as context on a `PolarsError`.

**For Vinyl:** Vinyl's `ParseError` already has a kind, offset, column and page. The one idea worth
keeping is `WouldOverAllocate` as its own kind. A memory bound that refuses a read is neither
malformed nor unsupported, and the caller can retry it with a larger budget. That gives
`batches(engine, memory_budget)` a way to report a budget that cannot admit the work.

## 3. Metadata and the footer

Sources: `parquet/read/metadata.rs`, `parquet/handwritten_thrift/file_metadata_thrift.rs`,
`parquet/metadata/`.

- **One speculative read of the tail.** Read the last 64 KiB (`DEFAULT_FOOTER_READ_SIZE`), or the
  whole file if it is smaller. If the footer fits, slice it out with no second read. If not, read
  exactly `8 + metadata_len` bytes. This saves a round trip on remote storage and a syscall
  locally. Like Hardwood, Polars never reads the leading magic.
- **A hand-written footer decoder,** ported from arrow-rs 57. The generic Thrift codec is still
  used for page headers and the page index; porting those is listed as a follow-up. This is the
  design Vinyl already has.
- **A compact metadata model.** The decoder fills Polars' own `CompactFileMetaData`, not the
  generated Thrift structs, and drops fields that nothing in Polars reads. They report about 110
  bytes saved per column chunk.
- **Fields nothing reads are skipped where they stand.** For example, `ColumnMetaData.type_`
  uses `skip_vlq`, `encodings` uses `skip_list_of_varint`, and `path_in_schema` uses
  `skip_list_of_binary`. These typed skips avoid the generic recursive `skip`. A comment records
  that a general "skip a simple struct" helper was tried and gave no gain.
- **Statistics stay in the footer buffer.** `min_value` and `max_value` are stored as a
  `ByteRange` (offset and length) into the footer `Buffer`, which the metadata keeps alive. There
  is one footer allocation, not one per statistic. The deprecated `min`/`max` are skipped without
  allocating.
- **Reading only `num_rows`.** `decode_num_rows` reads `FileMetaData` until field 3 and stops.
  Thrift writes fields in ascending id order, so the schema and row groups are never parsed. A
  multi-file row count reads only this.
- **Lax empty lists.** fastparquet writes an empty optional list as the single byte `0x00` (count
  0, element type 0). Polars accepts element type 0 when the count is 0.
- **Encryption** is supported: `PARE` footers, and plaintext footers with encrypted columns and a
  footer signature. Vinyl refuses both, which is in scope.

## 4. Scan planning

Sources: `polars-stream/.../parquet/init.rs`, `row_group_data_fetch.rs`, `statistics.rs`,
`projection.rs`.

This is where Polars has the most to teach Vinyl's "Scan API and planning" items.

- **Pre-slice before anything else.** A `head` or `slice` is turned into the range of row groups
  it touches, plus a slice range relative to the first of them. Other row groups are not fetched.
- **Row-group pruning from statistics** (`calculate_row_group_pred_pushdown_skip_mask`). This
  produces a mask over the row groups. A comment points out that bounds can be compared only when
  the types allow an exact comparison: integers of any width compare with each other, and any
  other type must match the file's type. A scaled bound that would overflow (a decimal times its
  scale) gives "no order" and prunes nothing.
- **Pruning repeated at run time.** Ranges that a join builds while the scan runs (dynamic
  predicates) are checked again just before each row group is fetched. An unordered scan reads
  first the row groups that tighten those ranges the most.
- **Only the projected chunks are fetched.** A row group's projected column chunks become byte
  ranges. Empty chunks are dropped, and the ranges are merged when the gap between them is at most
  4 KiB and the merged span is at most 8 MiB (`MAX_GAP`, `MAX_SPAN`).
- **Filter-only columns are decoded first and dropped after.** The decoder records which
  projected columns are read only by the predicate. They are decoded first, used for the
  predicate, and dropped before rows are gathered. TODO's "filter-only columns" is the same idea.
- **Which columns can filter while decoding** (`filter_while_decoding` in `init.rs`): flat,
  non-float columns of the natively supported types, and dictionary columns. Floats, decimals,
  128-bit integers and `FixedSizeBinary` are decoded first and filtered after.

## 5. Decode

Sources: `arrow/read/deserialize/utils/mod.rs`, `utils/filter.rs`, `primitive/plain/`,
`primitive/integer.rs`, `dictionary_encoded/`, `expr.rs`, `polars-stream/.../row_group_decode.rs`,
`passes.rs`.

**A column chunk decodes into one array.** The page loop appends every page of a chunk to the same
target `Vec`, reserving each page's rows first. There is no array per page. Pages are slices of the
fetched chunk buffer (`Buffer::sliced`), with no copy.

**`PLAIN` fixed-width values are transmuted, not parsed.** When the Parquet and Arrow
representations match (`CAN_TRANSMUTE`, for example `INT32` to `i32`), the page bytes are viewed as
chunks of the value width (`ArrayChunks`) and copied into the target. Only types that need a
conversion (narrowing, decimals) run a per-value function.

**One filter type for every way of selecting rows** (`Filter`):

```rust
enum Filter {
    Range(Range<usize>),        // a slice: rows start..end of the chunk
    Mask(Bitmap),               // one bit per row
    Predicate(PredicateFilter), // evaluate as you decode
}
```

A filter is split at each page boundary (`split_at`). A range becomes two ranges, a mask two
masks, and a predicate is copied to both. This is how one row selection is applied across columns
whose pages start at different rows, which is the TODO's "apply one consistent row selection
across columns, including when page boundaries differ".

**Predicates on raw page bytes** (`primitive/plain/predicate.rs`, `integer.rs`). For a required
integer column with a `PLAIN` page, three kernels compare the stored bytes directly, without
decoding, and write a bitmap of matching rows:

- `decode_equals`: one needle.
- `decode_is_in`: up to 8 needles, padded to 8 by repeating the last one, so the loop is fixed.
- `decode_between`: `low <= v <= high` as **two unsigned intervals over the raw bits**. For a
  signed range that crosses zero, `low > high` when compared unsigned, so it is split into
  `[low, all ones]` and `[0, high]`. A one-sided comparison such as `> c` is `Between(c+1, MAX)`.
  The same kernel serves every integer width and signedness.

Columns with nulls (`page_validity.is_some()`) fall back to decode-then-filter. A comment marks
this as a missing optimization.

**Floats are never filtered on raw bytes.** `can_filter_on_raw_data` excludes `Float16`/`32`/`64`
because float equality is not byte equality (`-0.0 == 0.0`, NaN). Float pages are decoded to an
array, the predicate builds a mask, and the array is filtered.

**Dictionaries:** the predicate is evaluated once per dictionary entry, giving a mask over the
dictionary. A page is then filtered by looking up its ids in that mask. A dictionary-encoded page
in which no entry matches is skipped without decompressing. String columns are kept as codes plus a
dictionary only when the dictionary is small for the rows read (`dictionary_pays_off`).

**Predicate passes, replanned for each row group** (`passes.rs`). With several predicate columns,
a row group is decoded in passes. The first pass decodes the most selective column. Each later pass
decodes only the rows that earlier passes kept. The rest of the projection decodes last, on the
surviving rows. After each row group the passes are re-ordered from the selectivity measured
(`Selectivity { input_rows, kept_rows }`). A pass that keeps more than 85% of its rows is merged
into the next (`STAGED_MAX_KEPT_PERCENT`), because masking costs more than it saves.

**Pages skipped without statistics:** besides dictionary pages with no matching entry, a page is
skipped when the predicate is `is_null` and the page has no nulls. Polars does not read the page
index (`ColumnIndex`, `OffsetIndex`) at this revision.

## 6. Compression

Sources: `parquet/compression.rs`, `parquet/snappy.rs`, `parquet/read/compression.rs`.

- **Snappy** is the `snap` crate's decompressor, vendored and changed to write into uninitialized
  memory, which saves zeroing the output first. Zstd, LZ4 and GZIP come from crates.
- **The decompressed size must equal the declared size.** Zstd checks this explicitly ("zstd
  decompressed size does not match the page size"). The output is allocated at the declared size,
  with no expansion bound (section 1).
- **`DATA_PAGE_V2`:** the level sections are copied uncompressed, and only the bytes after them are
  decompressed. `is_compressed` defaults to true. An offset larger than the page is an error.
- The decompression buffer is reused across the pages of a column.

## 7. I/O

Sources: `polars-io/src/utils/byte_source.rs`, `polars-stream/.../parquet/builder.rs`,
`row_group_data_fetch.rs`, `polars-utils/src/mmap.rs`.

- **Local files use positional reads (`pread`), not mmap.** The streaming Parquet source picks
  `FilePread` for a local path. `Mmap` is used only when the caller passes an in-memory buffer,
  and the object store only for cloud URLs. Direct I/O (`O_DIRECT`) can be turned on, and the file
  is probed first to see whether it supports it.
- **A row group already in the page cache is not prefetched** (Linux 6.5+, `cachestat(2)`). It is
  read on the decode thread that needs it, which they measured as faster than copying it ahead on
  the blocking pool. Uncached row groups are prefetched so that I/O overlaps decoding. Pages can be
  evicted between the check and the decode, so the check is repeated just before the decode.
- **When mmap is used,** an unmap of 1 MiB or more runs on a background thread, in 32 MiB pieces,
  because `munmap` holds a lock on the file.
- One small interface for every source: size, suffix, prefix, range, and a set of ranges
  (`ByteSource`). This is the same shape as Hardwood's and Vinyl's `read_range`.

**For Vinyl:** this bears on the open mmap item in the TODO. Polars moved its local scans to
`pread`. Measure both before adopting mmap, as the TODO already says.

## 8. Parallelism and memory

Sources: `polars-stream/.../parquet/init.rs`, `mod.rs`, `row_group_decode.rs`,
`shared/pipeline_budget.rs`.

**A three-stage pipeline per file:** a prefetch loop (I/O, on tokio), a decode loop (CPU, on the
compute executor), and a distributor that hands finished morsels to the engine's pipelines.

**Three limits bound what is in flight** (comment in `init.rs`):

1. **Bytes:** a semaphore over the compressed projected bytes of the row groups fetched and not
   yet decoded. This is the main memory bound. It does not count the decompressed size, and the
   code says so: "actual memory usage can be substantially larger".
2. **Count:** a semaphore over the number of row groups in flight. It takes effect before the byte
   limit when row groups are small. The default is `2 × pipelines`, at least 16.
3. **The channel** between prefetch and decode, sized so that it is never the binding limit.

A row group larger than the whole window runs alone instead of deadlocking (`OversizedPermit`).
Local files keep a fixed window that grows only to give every decoder a task. Bytes above the
defaults come from one process-wide pool, a fraction of total memory, and are returned when the
scan ends.

**Work is split by values, not by columns.** A row group's columns are cut into tasks of about
2^20 values (`POLARS_PARQUET_DECODE_TARGET_VALUES_PER_THREAD`), so one large row group still
decodes on every thread. Prefiltered decoding splits into at most one task per pipeline.

**Order is a choice.** An ordered scan holds finished row groups behind the first unfinished one.
An unordered scan emits them in the order they finish, which suits aggregations.

**Backpressure:** the decode loop takes a slot before spawning (`num_pipelines + 1` in flight), so
a slow consumer stops decoding, which then stops prefetching.

## 9. Quirks of real-world files

| Quirk | Source | What Polars does |
|---|---|---|
| fastparquet writes an empty optional list as `0x00`, with element type 0 | `parquet_thrift.rs`, `read_list_begin` | Accepts element type 0 when the count is 0 |
| Pre-2019 writers fill the deprecated `min`/`max` | `file_metadata_thrift.rs` | Skips them and reads only `min_value`/`max_value` |
| A V2 page with compressed levels missing `is_compressed` | `read/compression.rs` | Treats it as compressed |
| A V2 page whose value section is empty after the levels (Polars issue 22170) | `read/compression.rs` | Does not call the decompressor |
| A column chunk's metadata cannot be read (missing decryption key) | `row_group_data_fetch.rs` | The prefetch ignores it, and the error surfaces when the column is decoded |

**For Vinyl:** `CompactReader::list_header` in `src/file/thrift.vx` refuses element type 0
(`is_value_kind` accepts 1 to 12), so a fastparquet footer with an empty optional list fails as
`Malformed`. No file in the corpus walk hits this, but a real writer produces it. Accepting type 0
when the count is 0 is a small change, and it needs a fixture.

## 10. Testing

Source: `py-polars/tests/unit/io/test_parquet.py` (264 tests) and the other `test_parquet_*.py`
files.

- **Property tests with Hypothesis.** Random DataFrames (0 to 1000 rows, 2 to 5 columns, random
  types and nulls) are written, read back with a filter, and compared with filtering in memory.
  The reader's selection is checked against an independent evaluation, not only its decode.
- **Tiny pages and row groups.** Tests write with `data_page_size=1` or `1024` and
  `row_group_size=1` or `2`, so selections cross many page and row-group boundaries. This is the
  same idea as Hardwood's batch sizes of 7 and 1.
- **Every strategy runs on the same data.** `parallel="prefiltered"`, `"columns"` and
  `"row_groups"` are each tested against one expected result. The staged prefilter has tests for
  its pass planning and for selectivity that changes between row groups.
- **pyarrow writes many fixtures,** with explicit encodings (`column_encoding={"a": "PLAIN"}`) and
  `use_dictionary=False`, which is the approach in `scripts/generate-parquet-fixtures.py`.
- **Regression tests are named by issue number,** for example
  `test_delta_binary_packed_prefilter_multi_page_28536`.
- Unit tests in Rust cover the encoders (`hybrid_rle/proptest.rs`).

## 11. What Vinyl can adopt

Ordered by the TODO item each one helps, earliest first.

| Idea | From | Vinyl TODO item | Fit |
|---|---|---|---|
| One `Filter` type: range, mask or predicate, split at page boundaries | `utils/filter.rs` | Shared scan plan; consistent row selection across pages | **Adopt now.** It keeps the plan from being tied to one comparison (the expansion map's "row ranges/masks"), and the page split is the cross-column row selection the TODO asks for |
| Filter-only columns decoded first and dropped before output | `row_group_decode.rs` | Shared scan plan | **Adopt now.** Record per projected column whether it is output or filter-only |
| A comparison on raw bits: `> c` as `Between(c+1, MAX)`, signed ranges as two unsigned intervals | `integer.rs`, `plain/predicate.rs` | Evaluate the comparison on the selected engine | **Adopt** for `INT32`. One kernel for all six operators on CPU and Metal, with no decode before the filter. Watch for `c = MAX` (`> MAX` selects nothing) |
| Floats are not compared as raw bytes | `plain/mod.rs` | Same | **Vinyl can go further.** `src/values/float_compare.vx` already compares encoded FLOAT bits for all six IEEE predicates, so FLOAT can filter on raw pages too, where Polars must decode first |
| Decode a chunk into one output array; pages are slices of the fetched buffer | `utils/mod.rs`, `page/reader.rs` | Decode the supported pages into typed columns | **Adopt.** It matches Hardwood's "decode straight into the output" |
| `PLAIN` fixed-width pages copied as whole values, not parsed one by one | `plain/mod.rs` | Same | **Adopt** for CPU (`extend_from_raw`, F3). On Metal, the page bytes can be the buffer |
| Prune row groups by statistics only when the types compare exactly | `statistics.rs` | Milestone 5 | **Later.** Keep the exactness rule in mind when it comes |
| Predicate passes reordered from measured selectivity; merge a pass that keeps more than 85% | `passes.rs` | Milestone 5 (prefilter vs full decode) | **Later.** Milestone 1 has one predicate. The 85% threshold is a starting point to measure, not a constant to copy |
| Memory bound by compressed bytes and by row-group count, with an oversized row group running alone | `pipeline_budget.rs`, `init.rs` | `batches(engine, memory_budget)` | **Adopt the shape, count decompressed bytes.** Polars admits by compressed size and says memory can be much larger. Vinyl's budget is a published contract, so admit by the decoded size, which the metadata gives (`total_uncompressed_size`, or rows × width for `PLAIN`) |
| `WouldOverAllocate` as its own error kind | `error.rs` | `batches` documented behavior when the budget cannot admit work | **Adopt.** A budget refusal is retryable and is neither malformed nor unsupported |
| Ordered or unordered output as an option | `mod.rs` | Preserve row order | **Later.** Milestone 1 promises order. Unordered output is a later option for consumers that do not need it |
| Work split into tasks of about 2^20 values, not per column | `mod.rs` | Milestone 5 scheduling | **Later.** Measure on Apple cores. The GPU wants larger batches |
| One 64 KiB tail read for the footer | `read/metadata.rs` | `read_footer` | **Adopt when remote input comes.** Locally, Vinyl reads 8 bytes then the footer, two reads; measure whether one read is faster |
| `num_rows` read without parsing the schema | `decode_num_rows` | Multi-file datasets (backlog) | **Later** |
| Statistics kept as ranges into the footer buffer | `file_metadata_thrift.rs` | Milestone 5 statistics | **Consider** when statistics are decoded. Milestone 1 skips them |
| `pread` for local files, mmap only for in-memory buffers; skip prefetch for cached pages | `byte_source.rs` | Map large files where suitable | **Evidence for the measurement.** Polars chose `pread`. `cachestat` is Linux-only; macOS has `mincore` |
| Hypothesis-style tests: random data, filter, compare with an in-memory filter, tiny pages | `test_parquet.py` | Test harness; acceptance | **Adopt** in the end-to-end tests: generate with pinned pyarrow at `data_page_size=1` and small row groups, and compare with `dump-parquet-reference.py` |

## 12. What not to copy

- **The missing bounds** in section 1: unbounded list pre-allocation, overlong varints, no page
  size limit, no codec-expansion bound, and silently cut `PLAIN` excess. Vinyl's rules are
  stricter and should stay so.
- **Errors without location.** A message string with no offset, column or page.
- **Query-engine machinery:** dynamic predicates from joins, the process-wide memory pool shared
  by concurrent scans, the cloud in-flight budget, `cachestat`, Hive partitions, the
  `RowCounts` resolve mode.
- **Encryption,** which is out of scope.
- **Environment variables as the tuning interface** (`POLARS_ROW_GROUP_PREFETCH_SIZE` and
  others). Vinyl's limits belong in the scan API.

## Benchmarks

Not run in this study. The TODO's second Polars item (pinned `read_parquet_schema` on the wide
footer, then `scan_parquet` with a projection and a filter) is still open.
