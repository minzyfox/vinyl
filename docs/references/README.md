# References

Notes on how other Parquet readers solve the problems that Vinyl faces. Each file covers one
library. The notes are options to choose from, not decisions. Make the choice when the TODO
item that needs it comes up, and record it there.

| Library | Language | File | Read at |
|---|---|---|---|
| Hardwood | Java | [hardwood.md](hardwood.md) | `be02397a` (2026-11-11) |
| Polars (`polars-parquet`, `polars-stream`) | Rust | [polars.md](polars.md) | `4ba28fb5` (2026-11-27) |
| cuDF (`libcudf` Parquet reader, `cudf_polars`) | C++/CUDA, Python | [cudf.md](cudf.md) | `5f02c053` (2026-11-30) |

Candidates to add: ArrowMetal (below), arrow-rs (`parquet` crate), DuckDB, Arrow C++.

## GPU Parquet readers

Found by web search on 2026-11-30; only cuDF has been read at the source.

- **cuDF** (NVIDIA, CUDA): [cudf.md](cudf.md). A 2026 paper calls it the only library that
  decodes and decompresses Parquet in GPU kernels
  ([arXiv 2602.17335](https://arxiv.org/html/2602.17335v3)); ArrowMetal below contradicts that.
- **hipDF** (AMD, ROCm): a port of cuDF to AMD Instinct GPUs, so the same design.
  `read_parquet` is marked experimental
  ([docs](https://rocm.docs.amd.com/projects/hipDF/en/latest/what-is-hipdf.html)).
- **ArrowMetal** (Apple, Metal; Swift, Apache-2.0,
  [singhpratech/ArrowMetal](https://github.com/singhpratech/ArrowMetal), v0.6.1 of 2026-11-08):
  the only Metal Parquet reader found. From its `docs/PARQUET.md`, not checked against the code:
  the host parses the footer and page headers; Metal kernels decode PLAIN, dictionary, RLE, DELTA
  and BYTE_STREAM_SPLIT pages, levels and nesting; Snappy and LZ4 pages are split between host
  and GPU, ZSTD, GZIP and Brotli run on the host. The file is mapped read-only and wrapped with
  `makeBuffer(bytesNoCopy:)`, as in Vinyl's E1. Levels use one 256-thread threadgroup per page,
  which Vx refuses (F19, ENGINES.md R9). It says damaged value bytes give wrong values, not an
  error. Its own benchmark: 50M rows x 8 columns, Snappy, M4 Max, 42 to 106 ms depending on where
  decompression runs. The next reference to study.
- None found for Vulkan, WebGPU or Intel SYCL/oneAPI.

## Papers

Read in full, not at the source. Each names the TODO items it informs; come back to it when the
item starts.

- **GPU-Accelerated Parquet Compaction and Index Construction for High-Cardinality Time-Series
  Databases** (Xu, Wang, Wang, Liu, Nankai University; CIKM '26, pp. 5510–5520,
  [doi:10.1145/3799682.3840797](https://doi.org/10.1145/3799682.3840797); code
  [Ke-Wng/GPU-Parquet](https://github.com/Ke-Wng/GPU-Parquet)). CPU+GPU (CUDA, A6000)
  compaction for GreptimeDB's Parquet LSM-tree. cuDF does all Parquet I/O. Up to 49.6× over
  GreptimeDB's CPU compaction, 2× over cuDF; tag-index build 3.8–5.2×. What carries over:
  - Writing ([#111](https://github.com/minzyfox/vinyl/issues/111)): once the sorting is
    fast, Parquet I/O takes most of the time, writing 52–70% and reading 22–24% (Fig. 7). The
    paper calls that out of scope; for Vinyl it is the work.
  - Engine selection ([#96](https://github.com/minzyfox/vinyl/issues/96)): a cost model per
    segment, a formula for each of CPU and GPU, fed with metadata (row count, distinct keys,
    key length). Warm-up assigns segments round-robin, then the model's numbers are updated
    from measured times (moving average, α ≈ 0.33). Error is 30–70% at first and under 10%
    only after about 15 rounds. Running CPU and GPU together beat "always GPU" by only 1.14× on
    average, and lost in 2 of 20 rounds (0.69×).
  - Pruning ([#92](https://github.com/minzyfox/vinyl/issues/92)): each row group's min/max
    key splits row groups into those whose key ranges overlap others and those that don't.
    That is the same metadata pruning reads.
  - Already in Vinyl: decode the key columns first and fetch the other columns by row position
    afterwards (`decode_rows`, #93), and work on dictionary codes instead of values (#72). The
    paper sorts strings as codes, 56–67× faster than sorting the strings (Fig. 4). Its
    dictionary spans several files, which matters only with multi-file datasets (#103).
  - Not for Vinyl: the Puffin inverted index (FST plus Roaring bitmaps).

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
says. It is the source of the field ids in [THRIFT.md](../THRIFT.md) and `src/file/metadata.vx`.
Update it, with this paragraph, when the reader needs fields from a newer format version.
