# Thrift compact protocol: design

Status: protocol layer implemented (`src/thrift.vx`), with sticky errors (see
[Measurements](#measurements)). Covers the TODO item "Implement the required Thrift compact protocol
parsing and unknown-field skipping", and sets up the next one (schema, row groups, column
chunks and page headers).

Parquet metadata is Thrift structs written with the compact protocol: the footer's
`FileMetaData`, and the `PageHeader` before every page. `read_footer` already gives a bounded
`ByteReader` over the metadata bytes ([`src/footer.vx`](../src/footer.vx)). This layer turns
those bytes into values, and refuses every byte sequence it cannot read without going outside
its input.

Field ids come from `parquet.thrift` in
[apache/parquet-format 2.14.0](https://github.com/apache/parquet-format/blob/04d56f291ff963e98bc37ab8100e2fc133ff583c/src/main/thrift/parquet.thrift)
(`04d56f29`), vendored as [references/parquet.thrift](references/parquet.thrift).

## The format

**Integers** are ULEB128 varints: 7 bits per byte, low bits first, and the high bit says
another byte follows. Signed types are zigzag-encoded first (`0, -1, 1, -2` → `0, 1, 2, 3`), so
small negative numbers stay short. An `i32` takes at most 5 bytes and an `i64` at most 10.
`i8` (`byte`) is one raw byte. `double` is 8 bytes, little-endian.

**Binary and string**: a varint length, then that many bytes. Thrift does not check that a
`string` is UTF-8.

**Struct**: a sequence of fields, ended by a stop byte `0x00`. Each field starts with one
header byte:

```text
  7      4 3      0
 +--------+--------+
 | delta  |  type  |     delta 1..15: field id = previous id + delta
 +--------+--------+     delta 0:     a zigzag i16 varint with the field id follows
```

The previous id starts at 0 in each struct, so a nested struct saves and restores it. A
`bool` field has no payload: its type nibble is the value (1 true, 2 false).

**Type codes** (the low nibble):

| Code | Type | Payload |
|---|---|---|
| 0 | stop | — (ends the struct) |
| 1, 2 | bool true, bool false | none in a field; one byte in a list |
| 3 | i8 | 1 byte |
| 4, 5, 6 | i16, i32, i64 | zigzag varint |
| 7 | double | 8 bytes LE |
| 8 | binary / string | varint length + bytes |
| 9, 10 | list, set | see below |
| 11 | map | see below |
| 12 | struct | fields until stop |
| 13–15 | — | invalid |

**List and set**: one header byte, size in the high nibble and element type in the low. Size
15 means the real size follows as a varint. Elements are written back to back with no field
headers. A `bool` element is one byte: 1 is true; 2, and 0 from some writers, are false.

**Map**: a varint size; if it is not 0, one byte with the key type in the high nibble and the
value type in the low; then the pairs. Parquet uses no maps or sets, but the skipper must read
them, or one stray field puts the stream out of step.

**Enums** are `i32`. **Unions** (`LogicalType`, `ColumnOrder`, `EncryptionAlgorithm`) are
structs with exactly one field set.

### The structs milestone 1 reads

Other fields are skipped. Starred fields are required by the format.

| Struct | Fields read (id) |
|---|---|
| `FileMetaData` | version\* (1), schema\* (2), num_rows\* (3), row_groups\* (4), encryption_algorithm (8): presence only, which means encrypted columns, so the file is refused |
| `SchemaElement` | type (1), type_length (2), repetition_type (3), name\* (4), num_children (5), converted_type (6), logicalType (10): presence and union field id only |
| `RowGroup` | columns\* (1), num_rows\* (3) |
| `ColumnChunk` | file_path (1): present means refused, meta_data (3), crypto_metadata (8): present means refused |
| `ColumnMetaData` | type\* (1), encodings\* (2), path_in_schema\* (3), codec\* (4), num_values\* (5), total_uncompressed_size\* (6), total_compressed_size\* (7), data_page_offset\* (9), dictionary_page_offset (11) |
| `PageHeader` | type\* (1), uncompressed_page_size\* (2), compressed_page_size\* (3), data_page_header (5) |
| `DataPageHeader` | num_values\* (1), encoding\* (2), definition_level_encoding\* (3), repetition_level_encoding\* (4) |

## How we parse it

Two layers, in two files:

- **`src/thrift.vx`: the protocol.** A `CompactReader` wraps a `ByteReader` and knows only
  the wire format: varints, zigzag, field headers, list and map headers, binary, and a generic
  `skip(type)`. It knows nothing about Parquet. This branch.
- **`src/metadata.vx`: the Parquet structs.** One decoder function per struct: a loop over
  field headers, a `match` on the field id, and a check of the wire type before reading.
  Next branch.

```text
fn decode_row_group(r : &mut CompactReader) -> Result<RowGroupMeta, ParseError> {
  r.begin_struct()?;                       // save the previous field id, check the depth
  let mut seen : u64 = 0;
  loop {
    let f = r.field_header()?;             // stop, or (id, type)
    if f.is_stop() { break; }
    match f.id {
      1 => { columns = decode_list(r, f, decode_column_chunk)?; seen = seen | bit(1); }
      3 => { num_rows = r.expect_i64(f)?;                       seen = seen | bit(3); }
      _ => { r.skip(f.kind)?; }            // unknown or unused field
    }
  }
  r.end_struct();
  require_fields(seen, REQUIRED_ROW_GROUP, r)?;   // names the first missing field
  ...
}
```

Sketch only; the final syntax follows what Vx compiles on the flat path.

### Rules for untrusted bytes

These follow the [Hardwood rules](references/hardwood.md#1-untrusted-input). Every failure is a
`ParseError` with the file offset of the start of the value that failed (the field header, the
list header, the first byte of the varint).

| Case | Rule | Kind |
|---|---|---|
| Varint longer than 5 bytes (`i32`) or 10 bytes (`i64`), or a 10th byte above 1 | error, never wrap | `Malformed` |
| Varint value too large for its type before un-zigzagging (above `u16::MAX` for `i16`, `u32::MAX` for `i32`) | error, never truncate | `Malformed` |
| Field id outside 1..32767, or a long-form id that does not fit `i16` | error | `Malformed` |
| Type code 13–15 | error: the length of what follows is unknown | `Malformed` |
| Binary length, list size or map size larger than the bytes that remain | error before any allocation (each element takes at least one byte) | `BadLength` |
| List size above `i32::MAX` | error, since a `Vec` cannot hold it (F3) | `BadLength` |
| Nesting deeper than 64, in decoding or in a skip | error | `Malformed` |
| Unknown field id | skip by its wire type | — |
| Known optional field with the wrong wire type | skip, treat as absent | — |
| Known required field with the wrong wire type | error naming the field | `Malformed` |
| Required field missing at the stop byte | error naming the field | `Malformed` |
| The input ends in the middle of a value | error | `Truncated` |

A wrong-type field is always skipped by the type it declares, never read as the type we
expected. Type codes are named constants, never literals in a `match`.

## Fast parsing: tricks and tradeoffs

Metadata is small next to the data it describes, but a wide file's footer can reach megabytes
(10,000 columns × 100 row groups is a million `ColumnChunk`s), and every page has a header.
Each choice below is measured before we claim it helps (see [Testing](#testing)).

1. **Binary values do not copy.** A `binary` or `string` read returns a `ByteReader` over the
   metadata buffer (`ByteReader::take`), not a `String`. Column names and paths are copied
   only when `schema()` builds its output. *Tradeoff:* parsed metadata points into the
   footer's `Vec<u8>`, so the `Footer` must outlive it. Vx cannot check this (F8), so the
   owner is documented, and parsed metadata is only reachable through the `Footer` value.
2. **One bounds check per value, not per byte.** `ByteReader::read_uleb128` takes the smaller
   of the type's longest varint and the bytes that remain, once, then reads through the raw
   pointer with no further checks. If the varint is still going at that limit, it is
   `Malformed` when the limit was the type's and `Truncated` when it was the input's. One-byte
   varints, which are most field values, return first. This is one loop, not the separate
   fast and checked paths first planned, so there is nothing for two paths to disagree on.
   The tests still place a varint at every distance from the end of its buffer.
3. **Skip, don't decode.** Statistics, key-value metadata, encoding stats, column orders,
   bloom filter and page index offsets are skipped. A skipped binary moves the position with
   one length check. *Tradeoff:* adding a field later means editing its decoder. The
   struct table above is the list to update.
4. **Row groups decode on demand.** The first pass reads the schema and the top-level fields.
   For `row_groups` it records where each `RowGroup` starts (a skip, no allocation), so a
   scan decodes only the row groups it reads, and only the `ColumnChunk`s of its projected
   and filter columns. `schema()` decodes no row group at all. *Tradeoff:* a scan of every
   row group walks those bytes twice (skip, then decode). Milestone 1 may decode eagerly
   and keep this shape, then measure the switch on a wide-footer benchmark.
5. **Allocate once per list.** A list's size is checked against the remaining bytes, then its
   `Vec` is created at that capacity, so `push` never grows it. Footer size bounds the total
   allocation.
6. **A bitmask for required fields.** Every field id in the structs we read is below 64, so a
   `u64` with one bit per seen field checks all required fields with one compare at the stop
   byte. The first missing bit names the field in the error. A duplicate field is accepted,
   and the last value wins, as in Apache Thrift.
7. **Enums stay `i32` in the protocol layer.** Mapping to Vinyl's enums, and handling unknown
   values, happens in `metadata.vx`, as in the Hardwood table: an unknown `Encoding` refuses
   only a page that uses it, while an unknown physical type or codec refuses the column.
8. **Errors cost nothing until they happen.** `ParseError` has a fixed reason pointer and an
   offset, with no formatting on the success path. The struct and field name go in `reason`.
   The protocol layer's errors are sticky: `CompactReader` keeps the first `ParseError`, moves
   to the end of its input, and returns plain values (0, an empty binary, a stop, a list or
   map of size 0), so every loop ends. A struct decoder checks `status()` once per struct and
   always before it returns `Ok`, and returns `Result<_, ParseError>` itself. The reader's
   byte reads use `ByteReader`'s `_status` forms, which report failure in a code, so no read
   on the hot path returns a `Result` (F13).
9. **Hand-written, not generated.** We decode about eight structs. A Thrift code generator
   for Vx is more work than the decoders and would hide the checks above. Revisit when the
   struct count grows (page index, statistics, V2 headers).

**Not chosen:** recursion with no depth limit (a crafted footer could overflow the stack);
decoding into an arena (there is no allocator API for it yet, and ownership is clearer with one
`Vec` per list); parsing on the GPU (metadata is shared CPU work, see
[ARCHITECTURE.md](ARCHITECTURE.md)).

## Testing

All Vx tests run through `scripts/test-vx.sh`: flat and AST code generators, and `-O3`.
`VX_FLAT_DBG=1` must show no fallback to the AST generator, since the struct boundaries and
`ByteReader` return `Result<_, ParseError>`.

1. **Hand-written vectors**, in `tests/vx/thrift.vx` (`hex("15 04 00")` builds the bytes),
   one check per rule above:
   - varints of 0, 1, 127, 128, 16383, 16384, and the largest `u32` and `u64` values;
     zigzag at 0, ±1 and the minimum and maximum of each type;
   - overlong varints (6 bytes for `i32`, 11 for `i64`, a 10th byte of 2), and every varint
     cut short at each length, and one followed by 0 to 12 more bytes;
   - field headers: each delta 1–15, the long form, an id of 0 and one above 32767, the
     stop byte, and a nested struct that restores the previous id;
   - bools in a field and in a list (bytes 0, 1, 2 accepted, 3 refused);
   - list headers with short and long sizes; sizes 14, 15 and 16; a size larger than the
     remaining bytes; a size above `i32::MAX`;
   - binary lengths of 0, the remaining bytes exactly, and one more;
   - skip of each type, map and set included; nesting of 64 accepted and 65 refused;
     type codes 13–15 refused;
   - sticky errors: the first error is kept over later ones, the reader is at the end of its
     input, every later read gives 0, an empty binary, a stop or an empty list or map, and an
     error deep inside a skip is reported at its own offset.
2. **Vectors from an independent encoder.** `scripts/generate-thrift-vectors.py` writes 120
   random structs (seeded) with Apache Thrift 0.25.0's Python `TCompactProtocol`. It computes
   a digest of each struct's field ids, types and values from its Python values, not from the
   bytes, and writes both into `tests/vx/thrift_vectors.vx` (checked in; `--check` verifies it
   is current). The Vx test decodes each vector into the same digest. The structs cover every
   type, field-id steps above 15 and downward (the long form), ids up to 32767, lists of 14 to
   40 elements, binaries of 128 bytes and more, maps and sets, and nesting. This catches a
   misreading of the format that hand-written vectors share with the parser.
3. **Skip walk over real footers.** `scripts/test-thrift-corpus.sh` runs
   `tests/corpus/thrift_skip.vx` over all 257 files of the pinned `parquet-testing` corpus
   (`scripts/fetch-parquet-testing.sh` first). Each footer must skip as one struct to exactly
   the end of its metadata, or be refused as encrypted; files the manifest marks malformed may
   give any `ParseError`. A file with encrypted columns and a plain footer (FileMetaData field
   8) ends its metadata with a 28-byte signature, a nonce and a tag, which may follow the
   struct. Result: 211 skip exactly, 11 encrypted footers are refused, and all 35 malformed
   files skip too; their damage is outside the metadata. This covers fields we never decode,
   such as statistics and key-value metadata, from real writers.
4. **Truncation and mutation**, in `tests/vx/thrift_footers.vx`, over the four generated
   fixture footers. A cut at every length must fail as `Truncated` or `BadLength`: the
   struct's stop byte is its last byte, so no prefix parses. Each byte set to 0x00, 0xFF and its
   complement, then 2,000 seeded changes of 1 to 4 bytes, must each give `Ok` or a
   `ParseError` with an offset inside the metadata, and never stop the program (about 12,000
   parses: 5,664 parse, 6,329 are refused).
5. **Speed.** `scripts/generate-wide-footer.py` writes a wide footer (1,000 columns × 100 row
   groups) with pyarrow, and `benchmarks/thrift_footer_speed.vx` times the skip on it. See
   [Measurements](#measurements). A full decode is timed when the struct layer exists.

Each test was checked by breaking the reader on purpose: 11 changes to `src/thrift.vx` and
`ByteReader::read_uleb128` (each limit removed or off by one, zigzag sign dropped, the nested
field id not restored, skipping by the wrong type) each fail `tests/vx/thrift.vx` at the
check aimed at them. Five changes run against the Thrift vectors; four fail, and the fifth
(reading a long-form field id as an `i32` varint) cannot change a valid id.

## Measurements

Apple M4 Pro, Vx `c1c1398dd8ad` at `-O3`, pyarrow 26.0.1. The footer from
`scripts/generate-wide-footer.py` is 7,096,318 bytes (100,000 `ColumnChunk`s with statistics).
Medians of 20 runs:

| What | Time | Rate |
|---|---|---|
| pyarrow `read_metadata`: read the file and decode the footer | 35 ms | 203 MB/s |
| Vinyl: open the file and read the footer bytes | 0.6 ms | |
| Vinyl: skip `FileMetaData`, sticky errors (`src/thrift.vx` now) | 14.4 ms | 490 MB/s |
| The same skip with `Result` on every read (before) | 130 ms | 54 MB/s |

The skip decodes nothing, so it is not comparable with pyarrow's full decode; the decode is
timed when the struct layer exists. With `Result` on every read, the skip was 3.6 times slower
than pyarrow's decode. The cause is
[F13](FRICTION.md#f13-a-result-with-a-large-error-type-is-slow-when-the-call-is-not-inlined)
([Vx#4138](https://github.com/vx-lang/Vx/issues/4138)): Vx passes `Result<_, ParseError>`
through memory as a byte-array union, and LLVM does not split it into registers, even when the
call is inlined.

**Decision: sticky errors in the protocol layer, `Result` at struct boundaries.** Moving the
reader to sticky errors took the skip from 130 ms to 23.6 ms. Most of the rest was the
`Result`s of `ByteReader::read_uleb128`, which is not inlined, and of the inlined `read_u8` and
`skip`; with their `_status` forms the skip takes 14.4 ms, 9 times faster than before. Every
check is kept (an earlier scratch variant reached 10 ms without the field-id, `i16` and
element-type checks). The mutation test gives exactly the same outcomes as before (5,664
parsed, 6,329 refused). *Tradeoff:* a forgotten check means using a 0 instead of propagating an
error. That is safe for bounds, since nothing reads past the end, but it must not produce a
wrong successful result, so each decoder checks `status()` before it returns `Ok`. Trick 4
(lazy row groups) is measured on this reader.

Comparing decoded metadata with the reference JSON belongs to the next TODO item, once the
struct decoders exist.

## Friction that applies

| Entry | Effect here |
|---|---|
| [F8](FRICTION.md#f8-byte-slices-do-not-carry-a-checked-length) no byte slices | Binary values are `ByteReader`s over the footer buffer, with a documented owner (trick 1). |
| [F3](FRICTION.md#f3-partly-addressed-vec-uses-i32-for-lengths-and-indices-and-has-no-reserve-or-set_len) `i32` `Vec` lengths | List sizes above `i32::MAX` are refused. Lists use `with_capacity` once (trick 5). |
| [F2](FRICTION.md#f2-fixed-vecget-and-vecset-were-much-slower-than-a-raw-pointer-at--o3) (fixed) | The varint fast path reads through the raw pointer, not a `Vec` (trick 2). `ByteReader` is a pointer view over its owner (F8), so it reads that way regardless; only code indexing a `Vec` directly benefits. |
| [F5](FRICTION.md#f5-still-present-for-i-in-0n-over-i32-keeps-checks-that-a-while-loop-removes-and-does-not-vectorize) `for` over `i32` | Byte loops use `while` with `u64` counters, as `ByteReader` does. |
| [F1](FRICTION.md#f1-fixed-a-result-whose-error-struct-has-an-option-field-left-the-flat-code-generator) (fixed) | `Result<_, ParseError>` stays on the flat code generator. Every test checks this. |
| [F11](FRICTION.md#f11-fixed-assertfalse--failed-the-compile-also-on-a-branch-that-may-never-run) (fixed) | `assert` now works in error branches, but bad input returns a `ParseError`; `assert` is only for the parser's own invariants. |
| [F12](FRICTION.md#f12-fixed-no-hexadecimal-integer-literals) (fixed) | Masks and magic numbers are hex literals. Type codes stay decimal, as the spec numbers them; tests build byte sequences with `hex("..")`. |
| [F13](FRICTION.md#f13-a-result-with-a-large-error-type-is-slow-when-the-call-is-not-inlined) `Result` cost | The protocol layer uses sticky errors and `_status` byte reads, not a `Result` per read: 14.4 ms instead of 130 ms on the wide footer. See [Measurements](#measurements). |

New friction found while implementing goes into [FRICTION.md](FRICTION.md), with a reproducer.

## TODO

This branch (protocol layer):

- [x] Vendor `parquet.thrift` from parquet-format 2.14.0 (`04d56f29`) into
      `docs/references/`, with its revision, as the source of field ids.
- [x] `src/thrift.vx`: `CompactReader` over `ByteReader`; type code constants.
- [x] Varints (`ByteReader::read_uleb128`, one bounds check per value); zigzag `i16`, `i32`,
      `i64` with range checks; `i8`, `double` (as bits).
- [x] Binary as a sub-`ByteReader`, with the length checked against the remaining bytes.
- [x] Field headers: delta and long form, stop, bool from the type nibble. `begin_struct`
      returns the enclosing struct's last id and `end_struct` restores it (Vx has no fixed
      arrays for a stack).
- [x] List, set and map headers, with sizes checked against the remaining bytes and `i32`.
- [x] Generic skip (`skip_field`, `skip_value`) for all types, with a depth limit of 64.
- [x] Helpers for the struct layer: `FieldHeader::has_kind`, `wrong_kind` (an error for a
      required field, a skip for an optional one), `field_bit` and `first_missing`.
- [x] Tests 1–4 above; `scripts/generate-thrift-vectors.py`.
- [x] The speed measurement (test 5), recorded in [Measurements](#measurements).
- [x] Decide `Result` or a sticky error for the protocol layer: sticky, applied, and
      remeasured (130 ms to 14.4 ms on the wide footer).
- [x] Vx issues for F12 ([Vx#783](https://github.com/vx-lang/Vx/issues/783), fixed) and F13
      ([Vx#4138](https://github.com/vx-lang/Vx/issues/4138), open).
- [x] Tick the TODO item in [TODO.md](TODO.md) once the decision is applied.

Next branch (struct layer, the following TODO item):

- [ ] `src/metadata.vx`: decoders for the structs in the table, with the unknown-enum policy.
- [ ] Lazy row groups (trick 4), if the wide-footer measurement supports it.
- [ ] Reject what milestone 1 does not support with named reasons: encrypted columns,
      `file_path` (external column chunks), codecs other than uncompressed, and so on.
- [ ] Compare decoded metadata with the reference JSON for every fixture.
