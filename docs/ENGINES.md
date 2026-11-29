# Engines: one reader, many kinds of hardware

How Vinyl is split so that a new encoding, a new type or a new device adds code in one place,
and nothing already written is rewritten. [DECODE.md](DECODE.md) is the CPU decode that this
design reorganizes. [ARCHITECTURE.md](ARCHITECTURE.md) has the goals.

Status: design. The probes in the evidence table ran at Vx `b7c41ef05dfb` on an Apple M4 Pro.

## Layers

```mermaid
flowchart TB
  API["Scan API: select, filter, plan, explain, collect, batches<br/>engine = Cpu | AppleGpu | later Auto"]
  L1["1. Host planning (CPU only, written once)<br/>input, footer, metadata, plan, page walk<br/>gives a work list of page spans"]
  L2["2. Element logic (written once)<br/>on Topology::Any, generic over M : Memory<br/>decode a word, compare INT32 / FLOAT bits, later levels,<br/>bit unpacking, dictionary lookup, validity bits"]
  CPU["3a. CPU driver<br/>loops, later tasks"]
  GPU["3b. GPU driver (its own module)<br/>transfer, spawn on(Device), across blocks / lanes"]
  L4["4. Arrow columns<br/>layout functions over Tensor<_, [?], Memory::M><br/>host arrays (core) and device arrays (GPU module)"]
  API --> L1 --> L2
  L2 --> CPU
  L2 --> GPU
  CPU --> L4
  GPU --> L4
```

| Layer | Holds | Knows about hardware | Module(s) |
|---|---|---|---|
| 1. Host planning | input, footer, metadata, `check_*`, plan, page walk | no: it runs on the host only | `input`, `footer`, `thrift`, `metadata`, `support`, `scan`, `pages` (new) |
| 2. Element logic | the meaning of each value: decode, compare, later levels and dictionaries | no: each function runs where it is called | `values` (new), `float_compare` |
| 3. Drivers | where the work runs, how it is split, what moves where | yes, one module for each kind of hardware | `exec_cpu` (new), `exec_gpu` (new, GPU builds only) |
| 4. Arrow columns | the Arrow memory layout, and where a column's buffers live | only "host or device" | `arrow` (new), device arrays in `exec_gpu` |

## Rules

| # | Rule | Why |
|---|---|---|
| R1 | Layers 1 and 2 import no driver, and name no topology or memory except through a generic parameter. | A CPU-only build must compile them. Without a machine file, a GPU memory has no path (E6002). |
| R2 | The meaning of a value is only in layer 2: one function, `on Topology::Any`, generic over `M : Memory`, with an `ensures reads_only(..)` or `writes_only()` clause. A driver loops and places. It never decodes or compares by itself. | Every engine then gives the same bits. A kernel can call only a function whose effects it knows. |
| R3 | Every engine reads the same work list from layer 1. | Each check on the file is written once. A driver gets only checked, in-bounds spans. |
| R4 | The GPU driver is a module that only GPU builds import. The scan core reaches a driver through the `Executor` trait, which the core declares and each driver implements. | The core never names the GPU, so it compiles anywhere. |
| R5 | Each driver publishes a capability table (types, encodings, codecs, sizes). `plan` refuses a feature that the chosen engine lacks, as `Unsupported`, and `explain` names it. A forced engine never falls back to another. | ARCHITECTURE.md: forced GPU execution reports instead of silently using the CPU. |
| R6 | Arrow layout (offsets, validity bitmaps, values) is written once, as functions over `Tensor<_, [?], Memory::M>`. Holder structs exist once for each memory kind, because a struct cannot be generic over memory (FRICTION F17). | Milestone 2 adds validity and milestone 4 adds offsets, once, for every engine. |
| R7 | Each engine passes the same reference tests, with exact bits. The GPU is also checked with its CPU copy (`VX_METAL=0`) and with Metal dispatch confirmed. | The same results on every engine is the contract. |
| R8 | A count, an index and a buffer length are below 2^31 on every engine. | Both `Vec` (F3) and a Metal tensor index are 32-bit. |

## Layer 1: the work list

The page walk of `decode_chunk` ([src/decode.vx](../src/decode.vx)) moves here, unchanged in its
checks ([DECODE.md](DECODE.md#step-1-decode-one-chunk)). It gives data, and decodes nothing:

```text
PageSpan      { body_offset: u64,  // in the chunk's bytes
                byte_len: u64, num_values: i32,
                first_value: i32 } // index of the page's first value in the chunk
ColumnWork    { column: i32, physical_type: i32, chunk: ChunkRange, pages: Vec<PageSpan> }
RowGroupWork  { row_group: i32, first_row: i64, num_rows: i64, columns: Vec<ColumnWork> }
WorkList      { row_groups: Vec<RowGroupWork>, predicate: Option<Predicate>, output: Vec<i32> }
```

`pages_of(chunk_bytes, chunk) -> Result<Vec<PageSpan>, ParseError>` does the walk.
A driver gets the chunk's bytes and its spans. Every span lies inside the bytes and holds exactly
`num_values * 4` bytes, so a driver needs no bound check of its own.

## Layer 2: element functions

Each one is the single definition of a meaning. A driver calls it for value `i`.

| Function | Meaning | Milestone |
|---|---|---|
| `plain_i32_at(bytes, at, i)` / `plain_u32_at` | the little-endian word of value `i` of a page | 1 |
| `i32_matches(v, op, c)` | `v op c` as signed integers | 1 |
| `f32_bits_matches(bits, op, c)` | IEEE `op` on encoded bits (`f32_bits_*`): NaN is unordered, -0 == +0 | 1 |
| `plain_i64_at`, `plain_f64_at`, `bool_at` | INT64, DOUBLE, BOOLEAN | 2 |
| `rle_bitpacked_*`, `dictionary_index_at` | levels and dictionary indices | 2 |
| `delta_*`, `byte_array_*` | strings and delta encodings | 4 |

Shape of each one:

```vx
pub fn plain_i32_at<M : Memory>(bytes : &Tensor<u8, [?], Memory::M>, at : i32, i : i32) on Topology::Any -> i32
ensures reads_only(bytes)
```

## Layer 3: drivers

```text
trait Executor {
  fn engine(&self) -> Engine                        // for plan, explain and capabilities
  fn capabilities(&self) -> Capabilities
  fn run(&mut self, work: &WorkList, input: &mut LocalFile) -> Result<Self::Output, ParseError>
  type Output                                       // HostBatch for the CPU, DeviceBatch for a GPU
}
```

| | CPU driver (`exec_cpu`) | GPU driver (`exec_gpu`) |
|---|---|---|
| Built in | every build | builds with a machine file that declares the device (`--machine`) |
| Bytes in | the chunk buffer, as a host tensor | the chunk buffer in device memory (a `transfer`, or a mapped file with no copy: experiment E1) |
| Decode | `for` over the values of each span | one lane for each value: `spawn on(Topology::Device)`, `across blocks`, `across lanes` |
| Filter | a mask, then the selected row numbers | a mask, then a prefix sum to the selected row numbers |
| Gather | each output column at the selected rows | one lane for each selected row |
| Parallel | one thread, then `tasks` across chunks | the grid |
| Output | host Arrow arrays | device Arrow arrays; `to_host()` is a `transfer` |
| Checked | the reference tests | the reference tests, with Metal dispatch confirmed and with `VX_METAL=0` |

A driver for another GPU kind reuses `exec_gpu`'s source when the machine file names its
levels (`blocks`, `subgroups`, `lanes`). Vx emits PTX for NVIDIA and Metal Shading Language for
Apple from the same kernel. One Vx build carries one dispatch library, so each build targets one
GPU kind.

## Layer 4: Arrow columns

The buffers of a column follow the Arrow layout: little-endian values, contiguous, and later a
validity bitmap (milestone 2) and offsets (milestone 4).

| Part | Where | Note |
|---|---|---|
| Layout functions: values length, validity bit `i`, offsets of `i` | `arrow`, generic over `M` | written once |
| Host arrays: `HostInt32Array`, `HostFloat32Array`, `HostBatch` | `arrow` | `Tensor<_, [?]>` in CPU memory |
| Device arrays: `DeviceInt32Array`, ..., `DeviceBatch` | `exec_gpu` | `Tensor<_, [?], Memory::HBM>`; `to_host()` gives a `HostBatch` |
| Export to other programs | `arrow_c` (later) | the Arrow C Data Interface for host arrays, and the C Device Data Interface (`ArrowDeviceArray`, device type Metal) for device arrays |

Names carry a prefix (`Host`, `Device`, `Arrow`) because one name in two imported modules is
unusable (F15). The scan already has a `Schema`.

## Choosing the engine

| Stage | How | When |
|---|---|---|
| Explicit | The caller passes an `Executor`: `collect(&mut scan, &mut CpuExecutor {})` | milestone 1 |
| Capability check | `plan` checks the work list against the executor's capability table | milestone 1 |
| Automatic (`Auto`) | A policy picks the driver per scan, from the plan's sizes, the machine file's bandwidths and measured costs. It exists only in builds that have both drivers. | after both paths are measured (ARCHITECTURE.md) |

Vx designs a run-time choice of device (`Verified<T>`, docs/lang/types.md §3.1), but has not
built it. If it is built, `Auto` can use it instead of its own policy.

## Evidence

| Claim | Check | Result |
|---|---|---|
| One element function serves a CPU loop and a Metal kernel | [probes/engines/element_on_any.vx](../probes/engines/element_on_any.vx) | the same words on both. Metal dispatch reported. The same with `VX_METAL=0`. |
| `across` loops cannot run on the CPU | the same probe, with the loops in `spawn on(Topology::CPU)` | E6032: "the topology `CPU` has no levels" |
| A kernel can call only a function whose effects it states | the same probe, without `ensures` | an error that asks for `ensures reads_only(t)` |
| GPU code needs a machine file | the probe without `--machine` | E6002: "no hardware path exists" to `HBM` |
| A struct cannot be generic over memory | [repros/struct_generic_over_memory.vx](../repros/struct_generic_over_memory.vx) | E6025 on both code generators (F17) |
| Tensors of a run-time size in any memory | `Tensor<i32, [?], Memory::HBM>::new([n])` in the probe | works |

## Open experiments

| # | Question | Decides |
|---|---|---|
| E1 | How do the chunk's bytes become a tensor with no copy: read into a tensor, wrap the read `Vec`, or map the file? Vx gives a GPU tensor of a page-aligned view of a read-only mapped file with no copy. | the "bytes in" row of both drivers |
| E2 | Does an `Executor` trait with an associated `Output` type, implemented in a module that only GPU builds import, compile and dispatch? | R4 |
| E3 | GPU against CPU time for decode and filter, by chunk size, with first-use compilation apart | where `Auto` starts |

## Order of work

1. Layer 1 and 2 refactor: split `decode_chunk` into `pages_of` (layer 1) and element functions
   (layer 2). The same tests pass. E1 and E2 run first.
2. `arrow` with host arrays, and `exec_cpu`: decode, select and gather. `collect` on CPU matches
   every reference ([DECODE.md](DECODE.md) steps 2 and 3).
3. `exec_gpu` and device arrays: the same tests on Metal and with `VX_METAL=0`.
4. `batches(engine, memory_budget)`, export to Arrow C, `Auto`.
