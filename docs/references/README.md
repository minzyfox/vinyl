# References

Notes on how other Parquet readers solve the problems that Vinyl faces. Each file covers one
library. The notes are options to choose from, not decisions. Make the choice when the TODO
item that needs it comes up, and record it there.

| Library | Language | File | Read at |
|---|---|---|---|
| Hardwood | Java | [hardwood.md](hardwood.md) | `be02397a` (2026-11-11) |

Candidates to add: Polars (`polars-parquet`), arrow-rs (`parquet` crate), DuckDB, Arrow C++.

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
