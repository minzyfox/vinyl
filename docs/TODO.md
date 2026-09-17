# Vx Parquet Parser — Implementation TODO

## Purpose

Build a deliberately real, incrementally GPU-aware Parquet reader to expose Vx
language, compiler, runtime, standard-library, and diagnostics gaps. This is a
compiler-development experiment, not a production replacement for Arrow or
cuDF.

## Working principles

- Keep every phase independently testable with small, checked-in fixture files.
- Record every language/compiler/runtime obstacle as a reproducible issue or a
  regression test in Vx.
- Benchmark end-to-end stages, but treat performance as evidence for design
  work—not the first success criterion.
- Do not add compression or nested data until a preceding phase is reliable.

## Phase 0 — Project scaffold and success criteria

- [ ] Decide the initial supported-file contract: Parquet version, little-endian
      platforms, flat schema only, and a single required numeric column.
- [ ] Collect minimal valid fixtures plus malformed/truncated counterparts.
- [ ] Define a result contract: CPU column buffer first; GPU-resident output in
      later phases.
- [ ] Create a friction log with: symptom, minimal reproducer, expected Vx
      behavior, actual behavior, and suggested compiler/language change.
- [ ] Establish a CPU reference output for every fixture.

## Phase 1 — Host-side byte and file substrate

- [ ] Open/read or memory-map a Parquet file using the available Vx stdlib/FFI
      surface.
- [ ] Define a bounded byte-reader abstraction: cursor, remaining bytes,
      little-endian integer reads, and checked slicing.
- [ ] Establish ergonomic error representation for malformed input and I/O
      failures.
- [ ] Parse and validate the Parquet magic bytes and footer length.
- [ ] Add tests for every out-of-bounds and truncated-read boundary.
- [ ] Log shortcomings in byte slices, unsigned operations, bounds diagnostics,
      errors, file I/O, mmap, allocation, or ownership.

## Phase 2 — Metadata and page discovery

- [ ] Parse enough Thrift compact protocol to read file metadata.
- [ ] Enumerate row groups, column chunks, and data-page locations.
- [ ] Validate offsets and lengths against the input file before use.
- [ ] Support one flat required primitive column and produce a page-work list.
- [ ] Test malformed metadata, unknown fields, excessive lengths, and large
      files.
- [ ] Evaluate whether dynamic collections and recursive/optional structures
      are natural to express in Vx.

## Phase 3 — CPU decoding baseline

- [ ] Decode uncompressed, plain-encoded `INT32` values from one data page.
- [ ] Extend to `INT64`, `FLOAT`, and `DOUBLE` only after the first path is
      tested.
- [ ] Materialize a contiguous typed output column and verify values against a
      known-good reader.
- [ ] Add batch/page iteration and row-group concatenation.
- [ ] Measure CPU end-to-end throughput and profile allocations/copies.
- [ ] Capture compiler issues around dynamic extents, output growth, loops,
      pointer arithmetic, and bounds-check optimization.

## Phase 4 — Placement-aware GPU decode prototype

- [ ] Keep file I/O, metadata parsing, and page scheduling on CPU memory.
- [ ] Define explicit host-page-byte to GPU-page-byte transfers.
- [ ] Implement a custom GPU kernel for fixed-width plain `INT32` decoding.
- [ ] Allocate and retain a GPU-resident decoded column buffer.
- [ ] Transfer results back only for correctness tests; permit GPU-resident
      consumers in the normal path.
- [ ] Measure transfer, allocation, kernel, and total pipeline time separately.
- [ ] Test capacity/admission diagnostics using intentionally oversized batches.
- [ ] Record whether custom irregular GPU kernels, dynamic launch sizing, and
      device-side byte access are expressible and correctly lowered.

## Phase 5 — Encoding and nullability pressure tests

- [ ] Implement RLE/bit-packed decoding for a constrained integer case.
- [ ] Implement definition-level decoding and nullable primitive outputs.
- [ ] Decide/output-test an explicit null-mask representation.
- [ ] Add dictionary-encoded primitive columns, including dictionary bounds
      validation.
- [ ] Evaluate SIMD/vector support, branching behavior, scatter/gather needs,
      and CPU/GPU result agreement.

## Phase 6 — Pipeline and residency experiment

- [ ] Reuse host and device buffers across pages/batches.
- [ ] Establish whether Vx can express overlapping I/O, transfer, decode, and
      downstream consumption; document any missing async/future primitives.
- [ ] Test multiple GPU placements if available, including movement and capacity
      diagnostics.
- [ ] Add a GPU-side consumer such as filter, predicate evaluation, or simple
      aggregation to avoid an artificial immediate download.
- [ ] Compare persistent-residency and per-page-transfer designs.

## Phase 7 — Deferred complexity

- [ ] Integrate Snappy or Zstd through a clearly bounded FFI/library path.
- [ ] Support `BYTE_ARRAY` / strings with offsets plus a values buffer.
- [ ] Support repeated/nested schemas and repetition/definition levels.
- [ ] Evaluate page indexes, statistics, predicate pushdown, and selective
      reads.

## Completion artifacts

- [ ] A supported-features matrix and explicit non-goals.
- [ ] Small fixtures and differential tests against a trusted reader.
- [ ] A benchmark report separating parsing, copies, allocation, decoding, and
      end-to-end time.
- [ ] A consolidated list of Vx issues, each linked to a minimal parser
      reproducer or regression test.
- [ ] A short design retrospective: which placement/type-system features made
      the project clearer, and which language/runtime gaps mattered most.
