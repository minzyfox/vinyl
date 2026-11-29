# Vinyl architecture

Proposed direction. The API examples describe intent, not settled Vx syntax.

## Goals

- Build the fastest practical Parquet reader, measured across full scans, selective
  reads, small files, and CPU and GPU workloads. Add writing once reading is in place.
- Provide a small, predictable API with column selection, filters, streaming
  batches, clear errors, and explicit control over execution.
- Support CPU and Apple GPU execution in the first milestone. Add other GPU
  targets later without changing the scan API.
- Keep memory use bounded and avoid unnecessary decoding, allocation, and data
  movement.
- Grow Vx alongside Vinyl. Vx is evolving fast. Improve the language, compiler,
  runtime, and standard library as this project exposes gaps. Keep reader and
  compute logic in Vx rather than hiding those gaps in foreign implementations.
- Preserve correctness on untrusted input. Unsupported features return clear
  errors. Performance claims name the hardware, workload, and supported features.

## First milestone: one useful scan on CPU and Apple GPU

Read local Parquet files with flat, required `INT32` and `FLOAT` columns, plain
encoding, uncompressed data page V1, and multiple pages and row groups.
Support projection and a single numeric comparison filter. Both CPU and Apple
GPU execution must decode values and evaluate the filter. CPU metadata parsing
is shared by both paths. GPU execution uses Vx's Metal backend.

Proposed user API:

```text
scan = parquet.scan("measurements.parquet")
    .select(["sensor_id", "temperature"])
    .filter(col("temperature") > 20.0)

scan.schema()                         // inspect column names and types
scan.explain(engine = apple_gpu)       // inspect the proposed execution
scan.collect(engine = cpu)            // collect a host table
scan.collect(engine = apple_gpu)      // collect the same result on the host
scan.batches(engine = apple_gpu,
             memory_budget = budget) // consume bounded batches
```

Batches retain their execution location. GPU batches can feed a Vx GPU consumer
without a host copy. An explicit `to_host()` operation makes them CPU accessible.
Forced GPU execution reports unsupported capabilities instead of silently using
CPU decoding. Preserve row order and the same value semantics on both engines.

Done when: both engines match reference results, malformed files return errors,
and a GPU consumer runs on decoded batches. Publish end-to-end timings, time to
first batch, and peak memory. Separate first-use compilation from steady-state
execution. This milestone establishes a measured foundation, not a fastest-reader
claim.

The initial restrictions will expand: more types, nullable and nested data,
encodings, compression, richer filters, multi-file and remote input, and additional
GPU targets. The [TODO expansion map](TODO.md#expansion-map) tracks these follow-ups,
including work beyond the scheduled milestones. Automatic engine selection follows
measurements of the explicit CPU and GPU paths.

## Proposed architecture

| Component | Responsibility |
|---|---|
| Scan API | Describe inputs, projected columns, filters, and execution preferences. |
| Input | Own access to the file and supply requested byte ranges. Start with local files. |
| Metadata reader | Parse the footer, schema, and page descriptions on the CPU. Validate each region before decoding it. |
| Scan planner | Resolve columns and filters, check engine capabilities, and describe the required work. Prune unnecessary work as support grows. |
| Executor | Schedule page batches on CPU or GPU under a memory budget. Coordinate input, decoding, and delivery to the consumer. |
| Decoders | Turn encoded pages into typed columns and evaluate supported filters on the selected engine. Add decompression as codec support grows. |
| Column batches | Own typed column data and its backing storage. Expose memory location and explicit host access. |
| Diagnostics | Explain execution choices and report errors, work skipped, timing, and memory use. |

Keep planning separate from execution. Both engines consume the same validated
plan and produce the same logical columns. [ENGINES.md](ENGINES.md) gives the layers that make
this hold: host planning, element logic shared by every device, one driver for each kind of
hardware, and Arrow columns. Pages are decoding units, while the
executor can group pages into larger batches. A slow consumer limits production
instead of allowing queued batches to grow without bound.

Keep row selection and output ownership explicit from the beginning. Specialize
execution for common data shapes without exposing those choices in user code.
Use Arrow-compatible column layouts for interoperability. Add automatic CPU/GPU
selection only after measurements support reliable decisions.

## Life of a scan

Consider the example above: read sensor IDs and temperatures where temperature
exceeds 20, using the Apple GPU.

1. **Describe the request.** The scan API records the file, selected columns,
   filter, and engine. Creating a scan does not decode its data.
2. **Inspect the file.** Input provides the footer bytes. The metadata reader
   validates the file structure and reads its schema and row groups.
   `schema()` can return here without decoding column values.
3. **Plan the work.** The scan planner resolves the requested columns, including
   any columns needed only by the filter. It checks that the selected engine
   supports the required types and encodings. `explain()` reports this plan.
   As pruning support grows, the planner excludes regions that cannot match.
4. **Prepare a batch.** The executor obtains the required page descriptions and
   byte ranges through the metadata reader and input. It admits work within
   the memory budget and prepares buffers for the selected engine.
5. **Decode and filter.** On Apple GPU execution, Metal kernels decode values
   and evaluate the temperature comparison. The same row selection applies to
   every output column. CPU execution performs the equivalent work through
   CPU decoders. Selective decoding can later avoid materializing rejected rows.
6. **Deliver columns.** Column batches own the resulting data and retain its
   execution location. A GPU consumer can continue on the device. `to_host()`
   provides host access, while `collect()` assembles a host table. The executor
   preserves row order even when work completes out of order.
7. **Continue or finish.** Batch consumption releases memory for further work.
   A slow consumer limits production. Completion, cancellation, or an error
   stops scheduling and releases resources after outstanding work finishes.

Diagnostics span every stage. Errors identify the file and, when known, the
column and page. Execution metrics distinguish reading, decoding, filtering,
and host access. No partial batch is presented as a successful complete result.

## What we learn from other systems

- **[Hardwood](references/hardwood.md):** defensive parsing, clear errors, page-based
  work, and separate flat and nested paths. Its CPU architecture informs the
  reader, while Vinyl adds GPU execution to the initial design.
- **[Polars](https://docs.pola.rs/api/python/stable/reference/api/polars.scan_parquet.html):**
  a declarative scan API, projection and predicate pushdown, and selective decoding.
  Plan for these early so the fastest read can avoid unnecessary work.
- **[Polars GPU engine](https://pola.rs/posts/gpu-streaming-backend/):** shared query
  semantics with separate execution backends, bounded streaming, and backpressure.
  Adopt these principles without requiring a full dataframe query engine.
- **[cuDF](https://docs.rapids.ai/api/libcudf/stable/classcudf_1_1io_1_1chunked__parquet__reader):**
  GPU Parquet reading, chunked output, and separate consideration of output and
  temporary memory. Adapt the architecture to Metal rather than depending on CUDA.
- **[cuVS](https://docs.nvidia.com/cuvs/home/):** GPU vector search and clustering,
  rather than Parquet parsing. Its role here is a downstream use case: decoded
  data should be usable by GPU compute without an obligatory host round trip.
