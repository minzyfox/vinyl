# Hardwood

A Parquet reader and writer for the JVM, with no required dependencies. It claims to be the
fastest Parquet reader on the JVM, and reads flat and nested schemas, every encoding in current
use, and all codecs but LZO.

- **Source:** `~/dev/hardwood`, read at `be02397a` (2026-11-11).
- **Where the design lives:** `ARCHITECTURE.md` is the map. The real detail is in `_designs/`
  (one document per subsystem) and `_plans/` (work in progress). The section headings below
  name the document each point comes from.
- **Phases:** each section says which TODO phase it helps.

## 1. Untrusted input

TODO phases 1, 2 and 4. Sources: `_designs/FILE_METADATA.md`,
`_plans/UNTRUSTED_INPUT_BOUNDS.md`, `_designs/VALUE_DECODE.md`.

**The principle: check a value where it is read, not where it is used.** A size checked at its
use fails as an index error that names neither the field nor the file. A size checked where the
parser reads it fails with an error that names the struct and the field:
`ColumnMetaData.data_page_offset — must be non-negative but was -1`. Vx contracts
(`requires`, `ensures`) may express some of these checks.

**No allocation is sized by a value from the file until something bounds it.** The bounds they
use:

| Bound | Applies to |
|---|---|
| The bytes present: the rest of the Thrift buffer, the enclosing region, the file | list counts, binary lengths, every offset and region length in the footer, page index and page headers |
| The bytes that must back a count | dictionary entries: `num_values × width ≤ length` (4 bytes for each `BYTE_ARRAY` entry) |
| The largest array the decoder allocates | a page's uncompressed size, a page's value count |
| The codec's largest possible expansion | a page's uncompressed size, against its stored size |
| The batch size | rows and values per batch, whatever a row group declares |
| A limit on what one read holds at once (added late) | the sum of dictionaries, pages and buffers |

**Thrift parser rules:**

| Case | Rule |
|---|---|
| Unknown field id | Skip it by its declared wire type. |
| Optional field of the wrong wire type | Skip it, treat it as absent, log a warning. |
| Required field of the wrong wire type | Error at that field, naming the field and both types. |
| Required field missing | Error at the struct's end, naming every missing field. |
| List with the wrong element type | Skip it element by element by the type it declares. Never decode its elements as another type: the stream gets out of step and the rest of the footer is misread. |
| List count, map size | At most the bytes that remain (each element takes at least one byte). A count past the `i32` range is an error, never truncated. |
| Binary or string length | At most the bytes that remain, checked before the allocation. |
| Varint | At most 10 bytes. |
| Field id | Within the `i16` range. Narrowing would fold an out-of-range id onto a real one. |
| Depth of a skipped value | At most 64 (Apache Thrift's default). |
| Depth of the schema | At most 500. Check it with a walk over the flat element list that does not recurse. |
| The schema list | The same walk checks that the list is one tree under the root, with every child each group counts. |
| Total length of all column paths | At most 256 characters per footer byte. A long group name over many leaves otherwise makes a small footer build huge path strings. |

They name the expected wire type through constants, never a hex literal: two wire codes one bit
apart select different branches without any error.

**Unknown enum values** (`FILE_METADATA.md`, "Enum values the reader does not know"):

| Enum | Unknown value |
|---|---|
| `Encoding` | an `UNKNOWN` value; a page that uses it is refused |
| `PageType` | error in a page header |
| `ConvertedType` | absent |
| `PhysicalType`, `RepetitionType`, `CompressionCodec` | error (so the whole footer fails) |

**Page checks** (`VALUE_DECODE.md`, "Page decode" and "Encodings and readers"):

- A data page's `num_values` is at most its column chunk's `num_values`.
- A page's encoding must be legal for the column's physical type. Check this before
  decompressing anything. They keep one table of encoding against type.
- `PLAIN`: bytes left over after the last value mean the file is malformed. Values of the wrong
  width (for example `FIXED_LEN_BYTE_ARRAY` written with `BYTE_ARRAY` length prefixes) would
  otherwise decode at the wrong boundaries.
- Readers bound their reads by the page's size, never by the buffer's length. A reused buffer
  can hold bytes from an earlier page.
- An RLE/bit-packed run header past the `i32` range, or a varint past 64 bits, is an error. A
  bit-packed group count past `i32::MAX / 8` would otherwise wrap.
- `DELTA_BINARY_PACKED` header counts are read as 64-bit and refused past `i32`. A block size of
  `2^32 + 128` would otherwise read as 128.
- `DELTA_BINARY_PACKED`: the last miniblock is padded to full length, and the decoder requires
  those bytes.
- `DELTA_BYTE_ARRAY` can rebuild gigabytes from a few bytes. Compute the rebuilt size from the
  lengths and check it before allocating.
- A dictionary id outside the dictionary is an error.
- The page CRC, when present, is checked over the stored (compressed) bytes.

**Fuzzing** (`UNTRUSTED_INPUT_BOUNDS.md`, stage 7). Their corpus seeds are `parquet-testing`'s
`bad_data` files and a file shaped like DuckDB's `42.parquet`: a one-entry dictionary and data
pages that claim 2^31 − 1 values in one RLE run. Without the page limit, that file runs the
reader out of memory.

**The memory limit for one read** (`UNTRUSTED_INPUT_BOUNDS.md`, stage 6). This came late and is
complex. A read must hold the dictionaries and pages of its current batch. They sum these and
fail the read when the sum passes a limit. Separately, a shared buffer limits what the reader
fetches and decodes ahead by choice. Leave this until the reader works.

## 2. Errors

TODO phase 1. Source: `_designs/EXCEPTION_MODEL.md`.

Every failure is sorted on two axes: can the caller retry, and is the fault in the file or in
the caller's code.

| Kind | Meaning | Retry |
|---|---|---|
| I/O error | the bytes did not arrive | yes |
| Malformed file (`ParquetReadException`) | the bytes arrived and are not valid Parquet | no |
| Unsupported (`UnsupportedOperationException`) | the file is valid and this reader cannot read it: encryption, a codec it lacks, an unimplemented encoding, a chunk stored in another file | no |
| Misuse (`IllegalArgumentException` and others) | the caller asked for something wrong | no |

Other rules:

- An error names the file, row group, column and page when they are known. A failure in a decode
  job is classified and given that context where the job's result is collected.
- No internal type reaches the caller.
- An annotation (logical type) the reader cannot use is dropped with a warning, and the column
  reads as its physical type. It does not fail the file.

**For Vinyl:** the planned `ErrorKind { Io, Truncated, BadMagic }` is too narrow. The four kinds
above, with the struct and field for a malformed file, cover more.

## 3. Metadata and the footer

TODO phases 1 and 2. Source: `_designs/FILE_METADATA.md`, "Footer read" and "Metadata model".

- Read the last 8 bytes (footer length and magic), then the footer. **Never read the leading
  magic:** nothing uses it, and on remote storage it costs a request at the other end of the file.
- Footer checks: a file shorter than 12 bytes; the `PARE` magic (encrypted footer); a magic
  other than `PAR1`; a negative footer length, or one that reaches into the leading magic; a
  footer that carries `encryption_algorithm` (encrypted columns with a plain footer).
- A column chunk with a `file_path` keeps its data in another file. Refuse it when the chunk is
  read, not when the footer is parsed, so the file's schema stays inspectable.
- A column chunk with no `meta_data` is refused. A chunk with no values in a row group with rows
  is refused.
- Absent and empty are different: an optional list the writer left out is "absent", and one it
  wrote empty is "empty". Pruning depends on the difference.
- Statistics: prefer `min_value`/`max_value` over the deprecated `min`/`max`, which old writers
  filled in signed byte order. Fall back for each bound separately. `is_min_value_exact` and
  `is_max_value_exact` default to true.
- The page index (`ColumnIndex`, `OffsetIndex`) is checked for consistency when parsed: page
  counts agree, pages lie inside their chunk and do not overlap, first-row indexes increase.

## 4. Decode

TODO phases 3, 5 and 7. Sources: `_designs/VALUE_DECODE.md`, `_designs/COLUMN_READER.md`,
`_designs/READ_PIPELINE.md`, `_plans/1BRC_THROUGHPUT.md`.

**Decode straight into the output.** A page's values are written once, from the decompressed page
into the arrays of the batches that its rows belong to. There is no page-sized value array in
between. This was the main step in their throughput plan (`1BRC_THROUGHPUT.md`, stage 3).

**Read stored values in place.** An uncompressed `PLAIN` page of a fixed-width or `BOOLEAN`
column is read where it lies in the fetched or mapped bytes, with no copy.

**The all-present case.** If a page's definition-level stream is one RLE run at the maximum
level, every value is present. The page then has no validity array at all. A required column
always gets this case.

**Dictionaries:**

- Parse a chunk's dictionary page once. Every data page of the chunk decodes against it.
- A chunk can mix dictionary pages with `PLAIN` pages. A writer falls back to `PLAIN` when its
  dictionary fills up. Decode each page by its own encoding.
- A batch of a binary column never spans two chunks, so it uses at most one dictionary. A batch
  ends at a row-group boundary for such a column.
- The consumer can get each value's dictionary id and the dictionary itself. A consumer that
  groups or aggregates then works once per entry, not once per value. This is what makes their
  1BRC-style scan fast. The id of a null is -1.
- Ids are "all or nothing" per batch: if any value in the batch was stored `PLAIN`, the batch
  has no ids.
- Strings are decoded once per dictionary entry and shared.
- They refuse a `BOOLEAN` dictionary as unsupported.

**Output layout** (`COLUMN_READER.md`). It follows Arrow's nested layout:

- One validity bitmap for each nullable level, one offsets array for each repeated level, and
  offsets plus bytes for variable-length values.
- An offsets array has one more entry than items. The last entry is a sentinel, so a loop needs
  no special case for the last item.
- Only real items are counted. A null or empty list adds no child slot. `offsets[i+1] ==
  offsets[i]` means an empty or null list, and the validity bitmap says which.
- The value at a null position is unspecified. A consumer checks validity first.
- A record is never split across batches.

**Batch size** (`READ_PIPELINE.md`, "Batch sizing"). A byte budget for each batch, divided by
the bytes one row costs across the projected columns. A column costs its value width times its
list fan-out, plus two `i32` levels per value for a repeated column. The fan-out comes from the
row group metadata.

**Decode buffers.** Each worker reuses its buffers across pages. A buffer that grows past a set
size for one large page is dropped after that page, so a worker does not keep its largest page
for ever.

**Encodings they read** (`VALUE_DECODE.md`, "Encodings and readers"): `PLAIN`,
`RLE_DICTIONARY`/`PLAIN_DICTIONARY`, `DELTA_BINARY_PACKED`, `DELTA_LENGTH_BYTE_ARRAY`,
`DELTA_BYTE_ARRAY`, `BYTE_STREAM_SPLIT`, `ALP`, `RLE` (booleans). `BIT_PACKED` is refused for
values.

**`ALP`** (a new float encoding). The format makes the decode arithmetic exact:
`encoded * 10^factor * 10^-exponent`, as two multiplications with constant literals. A single
multiplication or a division gives values one unit in the last place off.

**SIMD.** Hardwood vectorizes one kernel, the count of non-null values in a definition-level
range. Bit unpacking of dictionary ids and levels is still scalar (their issue #680). This is a
place where Vx's SIMD could do better.

**Known limits** (`VALUE_DECODE.md`, "Boundaries"): levels and dictionary ids are expanded to one
`i32` per value; a page's levels are decoded whole, so a read that needs its first rows cannot
stop inside a page.

## 5. Compression

TODO phase 4. Source: `_designs/VALUE_DECODE.md`, "Page limit".

**Largest expansion of each codec,** used to bound the declared uncompressed size before
allocating:

| Codec | Largest output per stored byte | Why |
|---|---|---|
| Snappy | 64 per 3 bytes | a copy with a 2-byte offset is 3 bytes and copies at most 64 |
| LZ4, LZ4_RAW | 255 | each extension byte of a match length adds at most 255 |
| GZIP | 1032 | a deflate length-distance pair takes at least 2 bits for at most 258 bytes |
| Zstd | 32768 | a block is a 3-byte header plus at least 1 byte, and writes at most 128 KiB |
| UNCOMPRESSED | exactly 1 | stored size must equal the declared size |
| Brotli | no useful bound | a meta-block can write 16 MiB from a few bytes |

For a `DATA_PAGE_V2`, only the value section is compressed, so the bound applies to the declared
size minus the level sections.

**Other rules:**

- Every decompressor, `UNCOMPRESSED` included, must produce exactly the declared size.
- Give every native call both the input length and the output bound. Snappy's native call takes
  no output bound, so check the stream's own length field against the declared size first.
- LZ4: their library's "fast" decompressor takes only the output length and reads past the page
  when a header overstates it. Use a decompressor that takes both bounds.
- GZIP: they use libdeflate when present and fall back to the JDK.

## 6. I/O

TODO phase 1. Source: `_designs/INPUT_FILES.md`.

- One small interface for the bytes: `read_range(offset, length)`, `length()`, `name()`. Every
  read in the reader goes through it, so memory-mapped, in-memory and remote files are
  interchangeable.
- Memory-map the whole file once when it fits the platform's mapping size. Return slices of the
  mapping with no copy.
- **Check the range against the file size before touching the mapping.** A mapping past the end
  of the file raises `SIGBUS` when touched, not an error. Write the check so that
  `offset + length` cannot overflow.
- The file's name goes into every error message.
- The reader owns the files it is given, and closes them.

## 7. Parallelism

TODO phase 6. Sources: `_designs/READ_PIPELINE.md`, `_designs/THREADING.md`,
`_plans/1BRC_THROUGHPUT.md`.

- One scheduler for each read hands the pages of every column to a pool of workers, in row
  order. Each page task writes into the batches that its rows belong to.
- Back-pressure from the consumer limits how far the decode runs ahead.
- A "zero-thread" mode runs a read on the caller's thread alone. It makes tests deterministic,
  and they run the whole test suite in it too.
- **Once decode is fast, the consumer is the limit.** Their 1BRC numbers did not move with one
  consumer thread. The two options they measured: split the file by row-group byte ranges, with
  one reader and one consumer per split; or a callback that consumes each batch on the worker
  that finishes it. Plan for parallel consumers, not only parallel decode.

## 8. Quirks of real-world files

Collected from the "Boundaries" sections and the plans.

| Quirk | Source | What to do |
|---|---|---|
| parquet-java before 1.18 writes `num_nulls = -1` in V2 page headers when statistics are off | `FILE_METADATA.md` | Hardwood rejects it today. Accepting it is probably kinder. |
| Arrow writes unused dictionary entries | `UNTRUSTED_INPUT_BOUNDS.md` | A dictionary's count may exceed the chunk's value count. Do not treat that as malformed. |
| Old writers filled the deprecated `min`/`max` in signed byte order (PARQUET-1025) | `FILE_METADATA.md` | Prefer the new fields. |
| A writer falls back from dictionary to `PLAIN` part of the way through a chunk | `VALUE_DECODE.md` | Decode each page by its own encoding. |
| `FIXED_LEN_BYTE_ARRAY` values written with `BYTE_ARRAY` length prefixes | `VALUE_DECODE.md` | Caught by the `PLAIN` leftover-bytes rule. |
| DuckDB's `42.parquet`: pages of 2^31 − 1 values in one RLE run | `UNTRUSTED_INPUT_BOUNDS.md` | Bound a page's value count. A good fuzz seed. |
| Legacy two-level lists, and repeated fields with no `LIST` annotation | `NESTED_DECODE.md` | Needed for nested schemas. |
| A writer that cuts pages by size alone and RLE-encodes a constant column makes huge pages | `UNTRUSTED_INPUT_BOUNDS.md` | A valid file that a tight page limit would reject. |
| A codec id newer than the reader knows | `FILE_METADATA.md` | Hardwood fails the whole footer. Failing only that column's read is kinder. |

## 9. Testing

TODO phase 0 and every phase after it. Source: `TESTING.md`.

- **Differential tests against DuckDB.** The same query runs through the reader and through
  DuckDB, in process. Every fixture has a synthetic `__row__` column equal to the row's position,
  so results can be compared in file order with `ORDER BY __row__`. This checks which rows a read
  selects, not only how it decodes them.
- **Small batch sizes.** Every test that checks values runs again with the batch size set to 7
  (pages span many batches and batches span many pages) and to 1 (every record start is a batch
  edge).
- **A reference decoder.** A slow, simple decoder decodes a page whole. The fast readers are
  checked against it, and encoders round-trip through it.
- **Shuffled task order.** A test executor runs a read's jobs in a random order from a seed, and
  a failure names the seed.
- **Zero-thread mode.** The whole suite runs a second time with every read on the caller's thread.
- **Field-by-field coverage** (`FORMAT_COVERAGE.md`). Every field of every Thrift struct in the
  format is marked as used, parsed but unused, or skipped, with a link to the issue for each gap.
  More useful than a feature list.
- **Real-world files** are checked in separately from the synthetic differential fixtures.

## 10. Performance

Source: `PERFORMANCE.md`.

Published on a MacBook Pro M3 Max (16 cores), Java 25, 5 runs each:

| Test | Data | Column API | Row API |
|---|---|---|---|
| Flat (`FlatPerformanceTest`) | NYC yellow taxi trips 2016-01 to 2025-11: 119 files, 9.2 GB, 651M rows. Sums 3 of 20 columns. | 1.12 s, **8.2 GB/s** | 2.72 s, 3.4 GB/s |
| Nested (`NestedPerformanceTest`) | Overture Maps places: 882 MB, 9.2M rows. Reads every column. | 1.27 s, 693 MB/s | 1.96 s, 451 MB/s |

- Their benchmark downloads the data on the first run, so the same files can be used here.
- The 1BRC plan (`_plans/1BRC_THROUGHPUT.md`) compares against the DuckDB CLI, on an Intel N300
  pinned at 1.5 GHz: 1 billion rows, DuckDB 8.10 s, their best experiment 5.34 s.
- **For Vinyl:** the taxi set on the same kind of Mac gives a concrete target. It is more
  specific than "within 1.5x of arrow-rs".

## 11. What not to copy

- **JVM-specific work:** the rules that keep large arrays out of the garbage collector's
  "humongous" regions, multi-release JARs for the Vector API, virtual threads for I/O, FFM.
- **Features Vinyl does not need yet:** the row reader, the S3 range cache, footers supplied by
  the caller (`MetadataSource`), the Avro binding, the writer.
- **The full memory accounting for one read**, until the reader works and a measurement asks
  for it.
