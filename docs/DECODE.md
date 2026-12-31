# Page decode on CPU (milestone 1)

How a planned scan becomes values: read each planned column chunk, walk its pages, copy the
values into one array per column, select rows with the filter, and collect them in row order.

[ENGINES.md](ENGINES.md) splits this work into layers, so that the GPU and later devices reuse
it: the page walk below becomes layer 1, and the word decode and comparisons become layer 2.

Status: steps 1 to 3 are done on the CPU, for `PLAIN` and dictionary-encoded pages. Step 1 is `decode_chunk` in
[src/file/pages.vx](../src/file/pages.vx), tested by [tests/vx/decode.vx](../tests/vx/decode.vx). It is
split into the layers of ENGINES.md: `pages_of` does the page walk below and decodes nothing,
and `decode_spans` reads each value of the walked pages with the element functions
`plain_i32_at` / `plain_u32_at` ([src/values/plain.vx](../src/values/plain.vx)). A scan walks every planned
chunk once, in the work list ([src/file/work.vx](../src/file/work.vx)), before it decodes any. Steps 2 and 3 are `collect` ([src/exec/executor.vx](../src/exec/executor.vx)) with the CPU
driver ([src/exec/cpu.vx](../src/exec/cpu.vx)), the comparisons of
[src/values/compare.vx](../src/values/compare.vx) and the host arrays of [src/arrow.vx](../src/arrow.vx). The
Apple GPU path comes next.

## Scope

| In | Out (refused before any page is read) |
|---|---|
| Flat `INT32`, `INT64`, `FLOAT`, `DOUBLE` and `BOOLEAN` columns, required or optional (CPU) | Repeated columns, other types; optional columns on the Apple GPU |
| `PLAIN` values in V1 data pages, or dictionary indexes after a `PLAIN` dictionary page (CPU) | V2 pages, other encodings; dictionary pages on the Apple GPU |
| `UNCOMPRESSED`, `SNAPPY` and `ZSTD` chunks (CPU) | Every other codec; compressed chunks on the Apple GPU |
| Many pages per chunk, many row groups | Nested schemas, encryption |
| Zero or one comparison | Combined predicates |

`check_file_shape` and `check_column` ([src/file/support.vx](../src/file/support.vx)) refuse the right-hand
column at plan time. `check_page` refuses each page that is not a dictionary page or a V1 data
page of `PLAIN` values or dictionary indexes.

## Pipeline

```mermaid
flowchart LR
  P[ScanPlan] --> F{{"1. filter column,<br/>each row group"}}
  F --> S["selection per row group<br/>= rows where op holds"]
  S --> O{{"2. each output column<br/>in output order"}}
  O --> RG{{"each row group<br/>in file order"}}
  RG --> R["decode_spans over a view<br/>of the chunk in the mapping"]
  R --> G["gather at the<br/>row group's selection"]
  G --> A["HostArray<br/>in the HostBatch"]
```

A required column has no levels, so row `i` of a row group is value `i` of every chunk in it.
An optional column's chunk is decoded to one entry for each row too, with 0 in a null row's
slot, and a byte for each row that says whether it has a value (see "Optional columns" below),
so the same row numbers select it.
The filter column's row numbers select rows in all the other columns. The work goes one column
at a time, so only one decoded chunk is in memory at once. The pages were walked and checked
before the first decode, into the work list (src/file/work.vx); each chunk is read through a tensor
view of the mapped file, with no copy.

## Types

```text
ColumnValues  = Int32(Vec<i32>) | Float32Bits(Vec<u32>)   // FLOAT keeps its bits
Selection     = Vec<i32>          // row numbers inside one row group, ascending
HostArray     = Int32(HostInt32Array) | Float32(HostFloat32Array)   // src/arrow.vx
HostBatch     = { names: Vec<String>, arrays: Vec<HostArray> (in output order), num_rows: i64 }
```

A host array is a `Tensor<_, [?]>` in CPU memory and its length. A FLOAT array holds the bits,
the same bytes as Arrow's float32 buffer.

## Optional columns (alpha step A3)

A flat optional column has a maximum definition level of 1. Each V1 data page of it starts with
its definition levels, before its values:

```text
body = levels_len : u32 LE
       levels     : levels_len bytes, RLE/bit-packed hybrid, bit width 1, one level per row
       values     : PLAIN, one for each level of 1
```

`num_values` in the page header counts the levels, that is the rows. The hybrid decoder is
[src/values/hybrid.vx](../src/values/hybrid.vx): `next_run` reads one run header (an RLE run of
one value repeated, or a bit-packed run of groups of 8 values), and `read_levels` reads a page's
levels, counts the ones of 1, and writes a byte for each row when asked. It is written for bit
widths 0 to 32, so dictionary indexes (A4) reuse it. It refuses, with a file offset: a header
that runs past the stream or does not fit in 32 bits, a run of no values (as Arrow C++ does), an
RLE value that runs past the stream or does not fit its bit width, a level above the maximum,
the bytes of wanted bit-packed values past the stream, and a stream that ends before its rows.
The padding values of the last bit-packed run, and its missing padding bytes, are accepted.

The page walk (`pages_of`) reads the levels once to count the values, since a page's size must
be `4 + levels_len + plain_bytes(type, present)`. It refuses definition levels that are not
`RLE` (the deprecated `BIT_PACKED`) as `Unsupported`, a body shorter than 4 bytes as
`Truncated`, and a `levels_len` past the page as `BadLength`. An optional page of no rows may
have no bytes at all. Each `PageSpan` records where the levels and values are and how many
values are present. `decode_spans` reads the levels again into one byte for each row, reads the
present values to the front of the page's rows, and moves them from the last back to their rows
(`spread`), writing 0 in each null row.

The CPU driver selects rows by value, then drops the null rows from the selection
(`drop_nulls`), so a null never matches, also for `!=`. An output column that is optional gets
an Arrow validity bitmap, placed with the same selection as its values, and the null count; a
column with no nulls in the output leaves the bitmap out. The filter column's own output has no
nulls, as no null passes.

The tests: tests/vx/hybrid.vx round-trips random streams from an encoder of its own at every
bit width, and checks each refusal; tests/vx/decode.vx decodes hand-built optional pages and
checks each refusal of the walk; `fixtures/generated/nullable.parquet` (pinned pyarrow, one
optional column of each type with its own pattern of nulls, an all-null column, and both kinds
of run) has 9 reference queries in tests/vx/collect_reference.vx, with nulls; and the corpus
file `int32_with_null_pages.parquet`, written by parquet-mr, reads its 1000 rows and 275 nulls
as pyarrow does.

## Dictionary encoding (alpha step A4)

A dictionary-encoded column chunk starts with a dictionary page: `PLAIN` values of the column's
type, the dictionary's entries, in a page whose `DictionaryPageHeader` gives their number and
names their encoding `PLAIN` (format 2) or `PLAIN_DICTIONARY` (format 1). Its data pages then
hold indexes into the dictionary in place of values:

```text
body = [levels_len : u32 LE, levels]    // an optional column, as above
       bit_width  : 1 byte, 0 to 32
       indexes    : RLE/bit-packed hybrid, bit_width bits each, one for each present value,
                    to the end of the page
```

`RLE_DICTIONARY` (format 2, pyarrow's default) and `PLAIN_DICTIONARY` (format 1) data pages are
stored the same way. A writer switches a chunk to `PLAIN` data pages once its dictionary passes
its limit (pyarrow's `dictionary_pagesize_limit`, 1 MiB by default), so the walk takes each
page's encoding from its own header. A chunk's range starts at its dictionary page:
`chunk_start` in src/scan.vx takes `dictionary_page_offset` when it lies past the opening magic
and before `data_page_offset`, or when `data_page_offset` lies inside the magic (a chunk of no
rows may have only a dictionary page), as Arrow C++ does for the first case.

The page walk (`pages_of`) reads the dictionary page and records where its values are in every
later `PageSpan` (`dict_offset`, `dict_values`). For each dictionary-encoded page it reads the
bit width, then the runs of indexes, with `check_index_runs` (src/values/hybrid.vx, the decoder
of the levels): each run's header and bytes, and that they hold the page's present values. It
does not read each index to check it against the dictionary's size, which cost as much as
decoding it ([#153](https://github.com/minzyfox/vinyl/issues/153)). The reader of the indexes
checks them as it reads them: `decode_spans` reads the dictionary once for each chunk, then the
indexes of each page to the front of its rows with `read_indices`, which refuses an index past
the dictionary, and looks each up, before `spread` moves them to their rows as for `PLAIN`
values. `decode_rows`, which reads only some indexes, first checks every one with
`check_spans`, so a scan refuses a bad index whichever rows it reads.

The error is the one a walk that read every index would give. A bad index reported by the decode
names its column and page, at its run's value or its byte, or at the page's compressed bytes in a
compressed chunk. When the walk fails, the earlier pages' indexes are checked first, in the
chunk and then, in the work list, in the chunks walked before it (`WorkList::first_error`); when
a driver fails, `collect` and the batches check the whole work list first. A required chunk of
indexes may be shorter than its rows' `PLAIN` values; the walk does not refuse it for that.

| Condition | Kind | Offset |
|---|---|---|
| A dictionary page that is not the chunk's first page | `Malformed` | page header |
| A dictionary page without its `DictionaryPageHeader` | `Malformed` | page header |
| A dictionary page in an encoding other than `PLAIN` / `PLAIN_DICTIONARY` | `Unsupported` | page header |
| A dictionary page of fewer than no values, or not the size of its values | `Malformed` | page header |
| A data page of indexes with no dictionary page before it | `Malformed` | page header |
| A page of present values with no bit width byte | `Truncated` | the byte after the levels |
| A bit width above 32 | `Malformed` | the bit width |
| An index of the dictionary's size or more | `Malformed` | the run's value, or the packed index's byte |
| Indexes that end before the page's present values | `Truncated` | the stream's end |

A page whose rows are all null may leave out the bit width and the indexes; pyarrow writes a
dictionary page of no entries for a column whose every row is null.

The filter compares each dictionary entry once, not each row. `decode_indexed` keeps each row's
index (0 in a null row and in the rows of `PLAIN` pages), and looks up the values only when the
filter column is output. The CPU driver turns the dictionary into a match table, one byte for
each entry, 1 when the entry passes (`match_table` in src/exec/cpu.vx, with the same key ranges
as a `PLAIN` value), and selects a dictionary-encoded page's rows by looking their index up in
it; a `PLAIN` page's rows are compared as before. Null rows are dropped after, as for `PLAIN`
pages. The Apple GPU refuses a column whose chunk metadata lists a dictionary, at plan time
("the Apple GPU does not read dictionary-encoded columns yet"), and a work list that holds a
dictionary-encoded page anyway, before any kernel runs.

The tests: tests/vx/hybrid.vx round-trips random indexes at every bit width through
`read_indices`, and checks that a dictionary one entry too small refuses them; tests/vx/decode.vx
decodes hand-built chunks (a dictionary page, then `RLE_DICTIONARY`, `PLAIN` and
`PLAIN_DICTIONARY` pages; optional pages; 100 rows from one run of width 0) and checks each
refusal above with its kind, offset and page; `fixtures/generated/dictionary.parquet` and
`dictionary_v1.parquet` (pinned pyarrow, format 2.6 and 1.0) have 10 reference queries each in
tests/vx/collect_reference.vx. In both, `id` and `wide` switch to `PLAIN` pages in every row
group (the generator lowers `dictionary_pagesize_limit` to 256 bytes so the files stay small),
`flag` is `PLAIN` (pyarrow writes no BOOLEAN dictionary), `gone` has a dictionary of no entries,
and `value` keeps NaN payloads apart. The fixture generator decodes every page, dictionary
indexes included, with an independent Python reader and checks each chunk against pyarrow. The
corpus files `alltypes_dictionary.parquet`, `alltypes_plain.parquet` (Impala) and
`plain-dict-uncompressed-checksum.parquet` read their numeric columns as pyarrow does, through
the CLI, and `column_chunk_key_value_metadata.parquet` (a dictionary page and no data page) is
now in scope.

## Snappy compression (alpha step A5)

pyarrow compresses with Snappy by default, so the alpha reads `SNAPPY` chunks on the CPU. A
page of such a chunk is one raw Snappy block (not Snappy's framing format): a varint of the
uncompressed length, then literal and copy tokens. In a V1 page the whole body is compressed,
definition levels included, and so is a dictionary page.

Where it happens: in the page walk, once for each chunk. `walk_pages` (src/file/pages.vx)
decompresses each page of a compressed chunk into one buffer for the chunk, back to back, then
runs the checks it runs on an uncompressed page (the levels counted, every dictionary index
checked) on that buffer. The chunk's spans then index the buffer, from 0, rather than the file;
`ChunkPages` says which. The work list keeps the buffer beside the spans, and the CPU driver
hands the decoders either a view of the file or a view of the buffer (`chunk_bytes`,
src/exec/cpu.vx), so `decode_spans`, `decode_rows` and `decode_indexed` did not change.
Decompressing again at decode time would decompress every page twice, as the walk needs the
levels and indexes.

The decoder is `snappy_decompress` (src/codec/snappy.vx), written in Vx. Before a page is
allocated:

| Check | Kind | Offset |
|---|---|---|
| `uncompressed_page_size < 0` | `BadLength` | page header |
| `uncompressed_page_size > 22 · compressed_page_size`: a 3-byte copy writes at most 64 bytes, so no block can hold more (`snappy_fits`) | `BadLength` | page header |
| The chunk's decompressed pages would pass its `total_uncompressed_size` | `BadLength` | page header |
| They would reach `2^31` bytes (F3) | `Unsupported` | page header |

So the allocation is bounded by the bytes in the file, and a batch can count a chunk's
decompressed bytes from its metadata. No Snappy chunk in the corpus or the fixtures decompresses
past its `total_uncompressed_size` (123 chunks). Then, while it decodes:

| Check | Kind | Offset |
|---|---|---|
| The length varint runs past the block, or does not fit in 32 bits | `Truncated` / `Malformed` | block |
| The block's length is not `uncompressed_page_size` | `BadLength` | block |
| A literal's length bytes, a literal, or a copy's offset run past the block | `Truncated` | the token's tag |
| A copy has offset 0, or reaches before the output's first byte | `Malformed` | the token's tag |
| A literal or copy writes past the length (a token after the output is full is one) | `BadLength` | the token's tag |
| The block ends before the output is full | `Truncated` | block end |

Each refusal carries the column and page. An error that the walk finds in decompressed bytes,
such as levels that run past the page, has no file offset of its own, so it is reported at the
file offset of the page's compressed bytes. A copy whose offset is at least its length is one
`memcpy`; a shorter offset overlaps the bytes it writes, and is copied a byte at a time.

The Apple GPU refuses a compressed column at plan time ("the Apple GPU does not read compressed
columns yet"), and its driver refuses a compressed chunk again, until the staging of
decompressed pages is designed (milestone 3).

Evidence:

- `tests/vx/snappy_vectors.vx`, generated by `scripts/generate-snappy-vectors.py`: 38 blocks
  from a token-level encoder of its own (every tag kind and length encoding, the longest offset
  of each copy, overlapping copies), a sweep of the share of output from copies from 0 to 100%,
  and blocks that pyarrow compressed. pyarrow 26.0.1 decompresses each to the same bytes. 16
  malformed blocks, each refused with its kind and offset, which pyarrow refuses too (its codec,
  or for a length other than the page's, its Parquet reader).
- `tests/vx/decode.vx`: hand-built Snappy chunks (required, optional, a dictionary page and
  indexes) and each refusal of the walk above, with its kind, offset and page.
- `types_snappy`, `nullable_snappy` and `dictionary_snappy` (fixtures/generated): the tables of
  `types`, `nullable` and `dictionary` written with Snappy. The generator decompresses each page
  with pyarrow's codec and checks it as it checks the others, and their references equal their
  twins'. Every reference query matches through `collect` and `batches`.
- The corpus: `datapage_v1-snappy-compressed-checksum`, `dict-page-offset-zero`, `nan_in_stats`
  and `single_nan` are supported now (9 files), and read as pyarrow reads them through the CLI,
  as do the numeric columns of `alltypes_plain.snappy`.
- Speed, not a gate (measurements wait until after the alpha): `benchmarks/snappy_speed.vx`
  on the sweep of `scripts/generate-snappy-sweep.py`, 4 MiB of output each, on an Apple M2 Pro at
  Vx `a41e74d89a85`: 3.1 GB/s with no copies down to 1.5 GB/s with all copies, 60 to 76 tokens a
  microsecond. pinned pyarrow (C++ Snappy) gives 6.0 to 4.3 GB/s on the same blocks.

## ZSTD compression (alpha step A5b)

Pinned Polars compresses with ZSTD by default (A6), so the alpha reads `ZSTD` chunks on the CPU
too, the same way: the page walk decompresses each page into the chunk's buffer, and nothing
after the walk changed. A page is whole ZSTD frames (RFC 8878): pyarrow and Polars write one
frame per page, with its content size and no checksum. Frames may follow each other, with
skippable frames between them, as libzstd's `ZSTD_decompress` accepts.

The decoder is `ZstdDecoder::decompress` (src/codec/zstd.vx), written in Vx. Its decoder of a
compressed block (FSE tables, Huffman-coded literals in one or four streams, the sequences and
their repeat offsets, and XXH64 for a checksum) comes from securl's `src/securl/zstd.vx`
(vx-lang/securl at `54cac698`), which decodes HTTP bodies that arrive in pieces and keeps a
history for its matches. Here a page is one whole input of known size, so a block decodes
straight into the chunk's buffer, which is also the history, and a match may not reach before the
start of its own frame: not into the page before it. The walk keeps one decoder for a chunk, so
the predefined tables are built once and the buffers are reused from page to page.

Before a page is allocated, the walk's checks are Snappy's, with ZSTD's bound: an RLE block of 4
bytes writes up to 128 KiB, so a page may claim at most 2^15 times its compressed bytes
(`zstd_fits`). The chunk's `total_uncompressed_size` and 2^31 bytes bound the rest, as for
Snappy. Then, while it decodes:

| Check | Kind | Offset |
|---|---|---|
| The input ends inside a magic number, a frame header, a block header, a block or a checksum, or a skippable frame runs past it | `Truncated` | frame, block or checksum |
| An unknown magic number, the frame header's reserved bit, or the reserved block type | `Malformed` | frame or block |
| A frame that needs a dictionary, or a window above 128 MiB (libzstd's default limit) | `Unsupported` | frame |
| A frame's content size is more than the page has room for | `BadLength` | frame |
| A block larger than its frame allows (128 KiB, or the window when smaller) | `Malformed` | block |
| A block that would write past `uncompressed_page_size` | `BadLength` | block |
| A compressed block that does not decode: a bad table, Huffman tree or bit stream, literals or a match that are not there, a match before the start of its frame | `Malformed` | block |
| A frame's output is not its content size, or its checksum does not match | `Malformed` | frame, or the checksum |
| The frames end before the output is full | `Truncated` | page end |

On an error the chunk's buffer is as it was. As for Snappy, each refusal carries the column and
page. One of securl's functions needed an edit to stay on the flat code generator (F27).

Evidence:

- `tests/vx/zstd_vectors.vx`, generated by `scripts/generate-zstd-vectors.py`: 22 inputs
  decompressed to the bytes pinned pyarrow 26.0.1 gives. 13 are frames that pyarrow compressed at
  levels -5 to 19: random, repeated and column-like bytes, several of more than one block
  (repeated tables and Huffman trees), and one over its level's window (a window descriptor). 9
  are built by the generator: raw and RLE blocks, no content size, a checksum, a skippable frame,
  frames back to back, and compressed blocks of RLE sequence tables. All share one decoder.
  23 malformed inputs, each refused with its kind and offset, which pyarrow refuses too (its
  codec, or for frames shorter than the page, its Parquet reader), among them a match into the
  frame before.
- `tests/vx/decode.vx`: hand-built ZSTD chunks (an RLE page past Snappy's bound, a page of a
  literal and a match, raw pages; optional; a dictionary page and indexes) and the refusals of
  the walk, among them a match into the page before, with its kind, offset and page.
- `types_zstd`, `nullable_zstd` and `dictionary_zstd` (fixtures/generated, 80 chunks, 1974
  pages): the tables of `types`, `nullable` and `dictionary` written with ZSTD at pyarrow's
  default level. The generator decompresses each page with pyarrow's codec and checks it as it
  checks the others, and their references equal their twins'. Every reference query matches
  through `collect` and `batches`, and the CLI gives the rows that their Snappy twins give.
- The corpus: none of its 8 files with ZSTD chunks is one that Vinyl reads (each has strings, an
  encoding, a nested schema or a page version of a later milestone), so the supported count stays
  at 9. Their 1047 ZSTD pages (238383 bytes) are compared page by page instead:
  `scripts/test-thrift-corpus.sh` decompresses each with `tests/corpus/zstd_pages.vx` and checks
  it against the digest of pyarrow's output (fixtures/parquet-testing/zstd_pages.json, from
  `scripts/generate-zstd-corpus-pages.py`), V2 pages after their uncompressed levels.
- Breaking any of 10 checks (the frame floor of a match, the checksum, the content size, the
  room for it, frames that end early, the largest block, the restored buffer, a block past the
  page, the bound, and the walk's choice of bound by codec) fails one of these tests.
- Speed, not a gate (measurements wait until after the alpha): `benchmarks/zstd_speed.vx` on
  the frames of `scripts/generate-zstd-bench.py`, 4 MiB of output each, one frame from pyarrow
  at levels 3 and 1, on an Apple M2 Pro at Vx `a41e74d89a85`: 0.78 to 0.87 GB/s for INT64,
  INT32 and text, 1.6 GB/s for runs of a few bytes, and 16 to 18 GB/s for random bytes, which
  are raw blocks. pinned pyarrow (libzstd) gives 1.1 to 1.9, 2.2 to 2.4 and 46 to 50 GB/s on
  the same frames. The decoder copies each page's compressed bytes once before it decodes them;
  [Vx#4913](https://github.com/vx-lang/Vx/issues/4913) finds securl's decoder 2 to 15% slower on
  the flat code generator than on the AST one.

## Decoding only the selected rows

With a filter, each output column other than the filter column is decoded one of two ways,
chunk by chunk (`gather_column` in src/exec/cpu.vx):

- **Every row, then the selected ones:** `decode_spans`, then a gather at the selection.
- **Only the selected rows:** `decode_rows` (src/file/pages.vx) gives one value for each
  selected row, in order. It skips a page with no selected row. A PLAIN page is read only at its
  selected values. An optional page's levels are read up to its last selected row, to find each
  selected value's rank among the page's present values. A dictionary-encoded page's indexes are
  read run by run up to it, and a bit-packed index only where a row wants it (`pick_indices`,
  src/values/hybrid.vx).

`CpuExecutor` chooses by the chunk's selectivity: only the selected rows when at most 1 row in
4 is selected, or 1 in 2 in a chunk whose first data page holds dictionary indexes, except in a
chunk of PLAIN BOOLEAN pages. The thresholds come from `benchmarks/selective_decode.vx`
([BENCHMARKS.md](BENCHMARKS.md#decoding-only-the-selected-rows)), and also keep the selective
decode within what `cost` counts (the comment of `SELECTIVE_RATIO`). `ForcedCpuExecutor
{ decode: .. }` forces either way, for tests and benchmarks.

The filter column is still decoded whole, as each of its values is compared, but a
dictionary-encoded filter column compares each entry once (above).

The tests: tests/vx/collect_reference.vx runs every reference query of every fixture in all
three modes (chosen, every row, only the selected rows); tests/vx/decode.vx checks `decode_rows`
against `decode_spans` gathered at 11 selections (every step from 1 to 4 at each phase, and none)
of hand-built PLAIN, optional, dictionary and mixed chunks; tests/vx/hybrid.vx checks
`pick_indices` at random ascending ranks, with nulls among them, at every bit width.

## Step 1: decode one chunk

Input: a `ByteReader` over the chunk's bytes (`base` = the chunk's file offset), the chunk's
`num_values`, the physical type and the file column (for error context).

```text
decode_chunk(r, num_values, type, column):
  require num_values <= MAX_VALUES              else Unsupported
  require num_values * 4 <= r.remaining()       else BadLength
  out    = zeroed(num_values) words
  filled = 0, page = 0
  while r.remaining() > 0:
    at = r.file_offset()
    h  = decode_page_header(reader over the rest of the chunk)
    check_page(h, at)                           // V1 data page, PLAIN
    require h.compressed == h.uncompressed      else Malformed
    require 0 <= h.compressed                   else BadLength
    skip h.header_len
    body = take(h.compressed)                   else Truncated
    n = h.data_page_header.num_values
    require 0 <= n <= num_values - filled       else Malformed
    require body.len == n * 4                   else Malformed
    bodies.push(body)
    filled += n, page += 1
  require filled == num_values                  else Malformed
  out = zeroed(num_values), then each body's words in order -> out
  return out
```

Every error from inside the loop carries `column` and `page` in its `ParseError`, and the file
offset of the byte that failed.

| Condition | Kind | Offset |
|---|---|---|
| `num_values >= 2^31` | `Unsupported` | chunk |
| The chunk is shorter than `num_values * 4` bytes | `BadLength` | chunk |
| The page header does not decode, or ends early | `Malformed` / `Truncated` | the header's field |
| V2, index page, or neither `PLAIN` nor dictionary indexes | `Unsupported` | page header |
| `compressed_page_size != uncompressed_page_size` | `Malformed` | page header |
| The page body runs past the chunk | `Truncated` | page body |
| A data page has no `data_page_header` | `Malformed` | page header |
| The page holds more values than the chunk has left | `Malformed` | page header |
| The page body is not `num_values * 4` bytes | `Malformed` | page header |
| The pages hold fewer values than the chunk declares | `Malformed` | chunk end |

Unlike Polars, a body longer than its values is refused, not cut silently.

All pages are checked before any value is written: `pages_of` returns one checked span per
page, and only then does `decode_chunk` read values. Each word is read as 4 little-endian bytes
(`plain_i32_at` / `plain_u32_at`, from a `tensor_view_1d` of the chunk's bytes), so the result
does not depend on the host's byte order. Vx has no cast between pointer types, so a `memcpy`
into the `Vec` is not possible. At `-O3` this runs at about 8 GiB/s
(`benchmarks/decode_speed.vx`: 64 MiB in 8 ms on an Apple M4 Pro at Vx `8b955de6`, the same
before and after the split into layers; 7 ms at `b7c41ef05dfb`). A FLOAT is never converted, so NaN payloads and signed zero stay exact.

## Step 2: filter and select

```text
select(values, op, constant) -> Selection:
  INT32:  rows where  i32_matches(values[i], op, constant)       (signed compare)
  FLOAT:  rows where  f32_bits_matches(values[i], op, bits)      (IEEE rules: NaN is
                                                                   unordered, -0 == +0)
  no filter: every row
```

`i32_matches` and `f32_bits_matches` ([src/values/compare.vx](../src/values/compare.vx)) are layer 2 element
functions, and define the comparison. They take the operator as a code (`op_code` in
src/scan.vx), so a kernel can call them too.

The CPU driver runs them in a second form, prepared once per scan: `i32_range(op, c)` or
`f32_bits_range(op, bits)` turns the operator and constant into a range of keys, and each value
is checked with `key_in(i32_key(v), ..)` or `key_in(f32_key(bits), ..)`: a subtraction and one
unsigned comparison, with no branch. A value's key is unsigned and ordered as the values are.
For FLOAT, -0 and +0 get adjacent keys, so a zero constant widens its range by one, and a NaN's
key lies outside every range that ends at an infinity, so only `!=`, a complement, holds for it.
Choosing among six branchy predicates at every value cost the CPU filter 3.9 times more
(`probes/filter_select.vx`; [BENCHMARKS.md](BENCHMARKS.md)). The GPU's mask kernel keeps
`i32_matches` and `f32_bits_matches`: every lane takes the same branch, so the operator costs it
nothing, and the range form measured 10 to 25 ms slower on `lt1` (190 to 196 ms against 205 to
217, Apple M2 Pro). Tests hold both forms to the same answers, so the engines agree.

Then gather each output column at the selected rows. A `FilterOnly` column is dropped after
the selection. A row group with an empty selection adds nothing.

## Step 3: collect

```text
collect(&mut scan, &mut CpuExecutor {}):            // src/exec/executor.vx
  p = scan.plan(executor.engine())
  m = scan.file.map()                               // the whole file, read-only
  w = work_list(p, &m)                              // every page of every planned chunk, checked
  if p has a filter:                                // the filter column is planned first
    for g in p.row_groups (file order):
      sels[g] = select(decode_spans(filter column of g), op, constant)
      if the filter column is output: append gather(values, sels[g]) to its array
  for c in p.output (output order):
    if c is the filter column: take its array from above
    else: out = tensor(count or p.num_rows)
          for g in p.row_groups: write gather(decode_spans(c of g), sels[g] or every row) into out
  return HostBatch
```

Each output column other than the filter column is written straight into a tensor of its final
length: step 1 has counted the selected rows, and without a filter the length is the plan's
`num_rows` (`plan` checked that every chunk holds its row group's rows). The filter column's
length is known only once every row group is filtered, so when it is output its selected values
are pushed into a `Vec` during step 1 and copied once into a tensor. Row order: row groups in file order, then
rows in page order. The values match the fixture references (`*.reference.json`): `full`,
`project_id`, `float_gt_20_project_id`, `float_gt_zero` and `no_matches`.

## Limits

| Name | Value | Why |
|---|---|---|
| `MAX_VALUES` (per chunk and per output column) | `2^31 - 1` | A `Vec` has `i32` lengths (FRICTION F3) |
| One chunk | `< 2^31` bytes, else `Unsupported` | `MappedFile` checks each chunk's range before its reader or view is made. The decode reads the chunk through a tensor view, whose index is 32-bit (R8); `read_range`'s `Vec` has the same limit (F3) |
| Reads per chunk | none: the file is mapped once | The page walk reads the chunk through a `ByteReader` over the mapping, and the decode through a tensor view of it. `read_range` now reads only the footer |
| Memory | one decoded chunk, the selections (each row group's has room for its rows: 4 bytes a row), and the output. An output filter column is held twice while its `Vec` (room for every row) is copied into its tensor. A dictionary chunk also holds an index a row, its dictionary and its match table. The decompressed pages of every compressed chunk of the run are held for the whole run: at most each one's `total_uncompressed_size` | `CpuExecutor::cost` counts this, and `batches` keeps it within a budget ([BATCHES.md](BATCHES.md)) |

## Tests

- Hand-built chunks (`tests/vx/decode.vx`): one page, many pages, an empty chunk, and each
  error row in the table above, with its kind, offset, column and page. (The header decode
  errors and the missing `data_page_header` are covered by `tests/vx/metadata.vx` and
  `check_page`.)
- The generated fixtures: every planned chunk decodes to the generator's values (`INTS[i % 8]`,
  `FLOAT_BITS[i % 18]`), exact FLOAT bits included. `multi_page_groups.parquet` covers many
  pages and four row groups.
- `malformed/truncated_page_header.parquet` and `truncated_payload.parquet`: refused with
  their kind, before or during the page walk.
- Step 2 (`tests/vx/compare.vx`): `i32_matches` and `f32_bits_matches` agree with the
  language's `i32` and `f32` operators for every operator on edge values: 486 INT32 and 1,944
  FLOAT cases, over the 18 FLOAT bit patterns of the fixtures (zeros, subnormals, infinities and
  NaNs of both signs). The key ranges give the same answers for every operator code, unknown
  ones too, on every pair of those values, on 20,000 pseudo-random values against each
  constant, and on each FLOAT constant's neighbouring bit patterns.
- Step 3 (`tests/vx/collect.vx`): for each fixture in scope, every column, a projection in
  reverse order, and every operator against 5 INT32 constants (filter column not output) and 7
  FLOAT constants (filter column output). The expected rows come from the generator's values and
  the language's operators, not from src/values/compare.vx. A request that `plan` refuses is refused by
  `collect` with the same kind.
- Step 3 (`tests/vx/collect_reference.vx`, generated by `scripts/generate-collect-reference.py`):
  `collect` matches every reference query of every fixture in scope: the row count, the columns
  and their order, and every value, FLOAT as bits.
- Each check fails when the code it covers is broken on purpose. For steps 2 and 3 that was
  checked by changing an operator, gathering every row despite the filter, reporting the
  unfiltered row count, and reading the row groups in reverse order.
