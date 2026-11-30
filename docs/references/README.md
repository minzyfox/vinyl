# References

Notes on how other Parquet readers solve the problems that Vinyl faces. Each file covers one
library. The notes are options to choose from, not decisions. Make the choice when the TODO
item that needs it comes up, and record it there.

| Library | Language | File | Read at |
|---|---|---|---|
| Hardwood | Java | [hardwood.md](hardwood.md) | `be02397a` (2026-11-11) |
| Polars (`polars-parquet`, `polars-stream`) | Rust | [polars.md](polars.md) | `4ba28fb5` (2026-11-27) |
| cuDF (`libcudf` Parquet reader, `cudf_polars`) | C++/CUDA, Python | [cudf.md](cudf.md) | `5f02c053` (2026-11-30) |

Candidates to add: arrow-rs (`parquet` crate), DuckDB, Arrow C++.

Each file follows the same outline, so libraries can be compared section by section:

1. What the library is, and the revision the notes describe.
2. Untrusted input: the bounds and checks.
3. Errors.
4. Metadata and the Thrift parser.
5. Decode: pages, encodings, dictionaries, output layout.
6. Compression.
7. I/O.
8. Parallelism.
9. Quirks of real-world files.
10. Testing.
11. Performance: published numbers and how they were measured.
12. What not to copy.

## Format specification

[parquet.thrift](parquet.thrift) is the Thrift definition of Parquet's metadata, copied unchanged
from [apache/parquet-format 2.14.0](https://github.com/apache/parquet-format/blob/04d56f291ff963e98bc37ab8100e2fc133ff583c/src/main/thrift/parquet.thrift)
(`04d56f29`, SHA-256 `d1d9a663d554…278f61`). It is under the Apache License 2.0, as its header
says. It is the source of the field ids in [THRIFT.md](../THRIFT.md) and `src/metadata.vx`.
Update it, with this paragraph, when the reader needs fields from a newer format version.
