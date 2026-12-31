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

| Layer | Holds | Knows about hardware | Source |
|---|---|---|---|
| API | `Scan`, its builder, `plan` and `explain` | no | `src/scan.vx`, `src/error.vx` |
| 1. Host planning | input, footer, metadata, `check_*`, page walk, work list | no: it runs on the host only | `src/file/`: `input`, `bytes`, `thrift`, `footer`, `metadata`, `support`, `pages`, `work` |
| 2. Element logic | the meaning of each value: decode, compare, later levels and dictionaries | no: each function runs where it is called | `src/values/`: `plain`, `compare`, `float_compare` |
| 3. Drivers | where the work runs, how it is split, what moves where | yes, one module for each kind of hardware | `src/exec/`: `executor` (the trait), `cpu`, `gpu` and `gpu_select` (GPU builds only) |
| 4. Arrow columns | the Arrow memory layout, and where a column's buffers live | only "host or device" | `src/arrow.vx`, device arrays in `exec::gpu` |

A directory holds one layer, so its imports show the rules: a file in `src/values/` imports
nothing from `src/file/` or `src/exec/` (R2). Import a module by its path, as `import vinyl::values::plain;`. Vx has no
path-qualified names yet (FRICTION.md, F15), so a function's name must still be unique across
the package.

## Rules

| # | Rule | Why |
|---|---|---|
| R1 | Layers 1 and 2 import no driver, and name no topology or memory except through a generic parameter. | A CPU-only build must compile them. Without a machine file, a GPU memory has no path (E6002). |
| R2 | The meaning of a value is only in layer 2: one function, `on Topology::Any`, generic over `M : Memory`, with an `ensures reads_only(..)` or `writes_only()` clause. A driver loops and places. It never decodes or compares by itself. | Every engine then gives the same bits. A kernel can call only a function whose effects it knows. |
| R3 | Every engine reads the same work list from layer 1. | Each check on the file is written once. A driver gets only checked, in-bounds spans. One check is the reader's: each dictionary index against its dictionary, which the CPU decode makes as it reads the indexes (`check_indexes`, #153). A driver that reads indexes must check them; the Apple GPU refuses their pages. |
| R4 | The GPU driver is a module that only GPU builds import. The scan core reaches a driver through the `Executor` trait, which the core declares and each driver implements. | The core never names the GPU, so it compiles anywhere. |
| R5 | Each driver publishes a capability table (types, encodings, codecs, sizes). `plan` refuses a feature that the chosen engine lacks, as `Unsupported`, and `explain` names it. A forced engine never falls back to another. | ARCHITECTURE.md: forced GPU execution reports instead of silently using the CPU. |
| R6 | Arrow layout (offsets, validity bitmaps, values) is written once, as functions over `Tensor<_, [?], Memory::M>`. Holder structs exist once for each memory kind, because a struct cannot be generic over memory (FRICTION F17). | Milestone 2 adds validity and milestone 4 adds offsets, once, for every engine. |
| R7 | Each engine passes the same reference tests, with exact bits. The GPU is also checked with its CPU copy (`VX_METAL=0`) and with Metal dispatch confirmed. | The same results on every engine is the contract. |
| R8 | A count, an index and a buffer length are below 2^31 on every engine. | Both `Vec` (F3) and a Metal tensor index are 32-bit. |
| R9 | In a kernel, each lane writes only at indices made from its block and lane numbers (`g * n + l`). A lane that needs data-dependent work finds it by reading: a search over page spans or prefix sums. No scatter, and no threadgroup per page. | Vx's race check refuses a write at an index read from a tensor, even when the host made the indices disjoint (E6032, FRICTION F19). Reads are free to depend on data. |
| R10 | Use `requires`, `ensures` and loop `invariant`s where they prove index or offset arithmetic that nothing checks at run time, or a fact a caller relies on; not to restate a body, not as struct value invariants, and not on public API. | A proven contract costs nothing: at Vx `76d91b803741` the optimized IR is identical with and without one, and compile time is within noise. Struct value invariants were not enforced before Vx `2812101afda5`, and the prover did not prove a binary search's bounds (FRICTION F21). Both work now, but the GPU's page search has no contract yet: its kernels cannot show `pages >= 1`. |

## Layer 1: the work list

The page walk ([src/file/pages.vx](../src/file/pages.vx), checks in
[DECODE.md](DECODE.md#step-1-decode-one-chunk)) runs here, once, before any driver. It gives
data, and decodes nothing. Built in [src/file/work.vx](../src/file/work.vx):

```text
PageSpan      { body_offset: u64,  // file offset of the page's values
                byte_len: u64, num_values: i32,
                first_value: i32 } // index of the page's first value in the chunk
WorkList      { plan: ScanPlan,    // row groups, planned columns and their chunks, predicate, output
                pages: Vec<Vec<Vec<PageSpan>>> }   // pages[c][g]; read with spans(g, c)
```

`collect` makes it: `plan`, then `LocalFile::map` (the whole file, read-only, once), then
`work_list(plan, &mapped)`, which runs
`pages_of(chunk : ByteReader, num_values : i64, column : i32) -> Result<Vec<PageSpan>, ParseError>`
over each planned chunk of the mapping, including the checks of the chunk as a whole. It walks in
the drivers' decode order (planned column 0 through every row group, then the next), so a
malformed file fails with the error that decoding chunk by chunk would meet first
(`tests/vx/work.vx` checks this). A driver gets the mapped file and the spans. Every span lies
inside its chunk and holds exactly `num_values * 4` bytes, so a driver needs no bound check of
its own. Spans are in file offsets: the CPU driver subtracts the offset of its view of each chunk;
a GPU driver reads them from its view of the file.

Mapping replaced `read_range` for chunks. On a 64 MiB chunk from the page cache
(`benchmarks/input_speed.vx`, `-O3`, Apple M2 Pro, medians of 5, three runs), mapping and decoding
took 12 to 13 ms, and reading and decoding 15 to 17 ms. Disk reads were not measured.

## Layer 2: element functions

Each one is the single definition of a meaning. A driver calls it for value `i`.

| Function | Meaning | Milestone |
|---|---|---|
| `plain_i32_at(bytes, at, i)` / `plain_u32_at` | the little-endian word of value `i` of a page | 1 |
| `i32_matches(v, op, c)` | `v op c` as signed integers | 1 |
| `f32_bits_matches(bits, op, c)` | IEEE `op` on encoded bits (`f32_bits_*`): NaN is unordered, -0 == +0 | 1 |
| `key_in(key, lo, span, invert)`, `i32_key`, `f32_key` | the two above, with the range prepared once per scan by `i32_range` or `f32_bits_range`: what the CPU driver runs (DECODE.md, step 2) | 1 |
| `plain_i64_at`, `plain_u64_at`, `plain_bool_at` | INT64, DOUBLE bits, BOOLEAN (one bit, least significant first) | A2 |
| `i64_matches`, `f64_bits_matches` (`f64_bits_*`) | as the two above, for INT64 and DOUBLE; a BOOLEAN compares as the INT32 0 or 1 | A2 |
| `key_in64`, `i64_key`, `f64_key`, `i64_range`, `f64_bits_range` | the 64-bit key ranges the CPU driver runs | A2 |
| `rle_bitpacked_*`, `dictionary_index_at` | levels and dictionary indices | 2 |
| `delta_*`, `byte_array_*` | strings and delta encodings | 4 |

Shape of each one:

```vx
pub fn plain_i32_at<M : Memory>(bytes : &Tensor<u8, [?], Memory::M>, at : i64, i : i64) on Topology::Any -> i32
ensures reads_only(bytes)
```

`at` and `i` are `i64`, so a chunk of 2 GiB or more needs no other function on the CPU, and a
loop over them keeps its checks out (FRICTION F5). A Metal kernel takes them too
(`probes/apple_gpu/plain_values.vx`); device tensors still hold fewer than 2^31 elements (R8).

## Layer 3: drivers

```text
trait Executor {
  fn engine(&self) -> Engine                        // for plan, explain and capabilities
  fn capabilities(&self) -> Capabilities
  fn cost(&self, plan: &ScanPlan, g0: i32, g1: i32) -> u64   // bytes for row groups g0 .. g1
  fn run(&mut self, work: &WorkList, file: &MappedFile) -> Result<Self::Output, ParseError>
  type Output                                       // HostBatch for the CPU, DeviceBatch for a GPU
}
```

Built so far ([src/exec/executor.vx](../src/exec/executor.vx)): `type Output`, `engine()`, `cost()` and
`run(&mut self, work: &WorkList, file: &MappedFile)`, with `collect<E : Executor>(&mut Scan, &mut
E)` and `batches<E : Executor>(&mut Scan, E, budget)`. `batches` gives a `Batches<E>`, a
`core::iter::Iterator` of `Result<E::Output, ParseError>`: whole row groups in file order, each
batch the longest run whose `cost()` fits the budget, read by the same `run`
([BATCHES.md](BATCHES.md)). `cost()` counts what `run` holds for a run of row groups, from the
metadata alone; each driver's count is beside it. The CPU driver decodes each chunk's spans with
`decode_spans`, through a tensor view of the chunk in the mapping, with no copy. `capabilities()` is
not on the trait: `explain(engine = apple_gpu)` must answer in a build without the GPU driver (R4),
so the table stays in the core, as `engine_reads` in src/scan.vx, until a driver needs more than a
type list. `engine_max_file` there says that the Apple GPU reads files below 2 GiB (R8), so `plan`
refuses a larger file for it and `explain` says why.

The GPU driver ([src/exec/gpu.vx](../src/exec/gpu.vx), `GpuExecutor`) transfers one view of the
mapped file, made from a `*const u8`, which the GPU reads in place (Metal wraps the mapping's pages
at each wait, with no copy), then decodes each output column in one launch: one lane for each output
row, which finds its page with `page_of`, a binary search over the column's page table (each page's
file offset and first output row, over every row group). Its output is a `DeviceBatch` of device
arrays; `to_host()` copies them into host arrays.

With a filter, one launch decodes the filter column and writes a mask of one byte per row (the
comparisons of src/values/compare.vx); `select_rows` ([src/exec/gpu_select.vx](../src/exec/gpu_select.vx)) turns
it into the selected row numbers, in order; then one launch per output column decodes those rows
only, one lane for each selected row. Vx has no prefix sum across lanes yet ([Vx#3872](https://github.com/vx-lang/Vx/issues/3872)), and a
lane cannot write at its prefix sum (R9), so `select_rows` takes three steps: each block's own
thread ranks its 256 rows serially and counts them; the host sums the block counts into offsets
(it needs the total to size the outputs anyway); and each selected row's lane searches the
offsets for its block and the ranks for its row. Only that module changes when Vx gets a
block-level prefix sum.

`tests/gpu/collect_gpu.vx` checks that the GPU driver gives the CPU driver's batches bit for bit:
five projections and, for every operator, the INT32 and FLOAT constants of `tests/vx/collect.vx`,
on all four fixtures in scope. `tests/gpu/types_gpu.vx` does the same for the INT64, DOUBLE and
BOOLEAN columns of `types.parquet`, comparing a BOOLEAN bitmap byte by byte. A BOOLEAN kernel
lane decodes the 8 rows of one byte of the output bitmap, so it still writes only its own
index. `tests/gpu/page_of.vx` checks the page search with empty pages,
and `tests/gpu/select.vx` the compaction on 42 masks. `tests/gpu/runs_gpu.vx` checks a plan
narrowed to a run of row groups, and `tests/gpu/batches_gpu.vx` the batches under a sweep of
budgets, both against the CPU driver. `tests/gpu/forced_gpu.vx` checks that a forced GPU scan
refuses each fixture outside its scope with the error of its plan or page walk, `Unsupported` when
the CPU reads the file, and launches nothing; and that mutated copies of the four fixtures in scope
give the CPU's rows, or are refused alike. `scripts/test-gpu.sh` runs them on every
code generator, on Metal (each test predicts its launches, and the log must show exactly that
many) and with `VX_METAL=0`.

| | CPU driver (`exec::cpu`) | GPU driver (`exec::gpu`) |
|---|---|---|
| Built in | every build | builds with a machine file that declares the device (`--machine`) |
| Bytes in | a tensor view (`tensor_view_1d`) of the chunk's `Vec`, with no copy | one page-aligned view of the whole mapped file, transferred at each `run`; the GPU reads it in place, as Metal wraps the mapping's pages at each wait, with no copy (`probes/engines/view_per_batch.vx`). Kernels read each span at its file offset (E1) |
| Decode | `for` over the values of each span | one lane for each output row: `spawn on(Topology::Device)`, `across blocks`, `across lanes`. The lane finds its page by a binary search over the spans' first values (R9) |
| Filter | a mask, then the selected row numbers | a mask of one byte per row; block ranks and counts, offsets on the host, then each selected row's lane searches for its row (`select_rows`, R9) |
| Gather | each output column at the selected rows | one lane for each selected row, decoding that row only |
| Parallel | one thread, then `tasks` across chunks | the grid |
| Output | host Arrow arrays | device Arrow arrays; `to_host()` is a `transfer` of each array to CPU memory |
| Checked | the reference tests | the reference tests, with Metal dispatch confirmed and with `VX_METAL=0` |

A driver for another GPU kind reuses `exec::gpu`'s source when the machine file names its
levels (`blocks`, `subgroups`, `lanes`). Vx emits PTX for NVIDIA and Metal Shading Language for
Apple from the same kernel. One Vx build carries one dispatch library, so each build targets one
GPU kind.

## Layer 4: Arrow columns

The buffers of a column follow the Arrow layout: little-endian values, contiguous, a validity
bitmap for an optional column on the host (alpha step A3; left out when no value is null), and
later offsets (milestone 4). The Apple GPU refuses optional columns (`engine_reads_nulls` in
src/scan.vx) until it decodes definition levels ([#77](https://github.com/minzyfox/vinyl/issues/77)),
and dictionary-encoded columns (`engine_reads_dictionaries`) until it decodes their indexes
([#78](https://github.com/minzyfox/vinyl/issues/78)).

| Part | Where | Note |
|---|---|---|
| Layout functions: values length, validity bit `i`, offsets of `i` | `arrow`, generic over `M` | written once |
| Host arrays: `HostInt32Array`, `HostFloat32Array`, `HostBatch` | `arrow` | `Tensor<_, [?]>` in CPU memory |
| Device arrays: `DeviceInt32Array`, ..., `DeviceBatch` | `exec::gpu` | `Tensor<_, [?], Memory::HBM>`; `to_host()` gives a `HostBatch` |
| Export to other programs | `arrow_c` (later) | the Arrow C Data Interface for host arrays, and the C Device Data Interface (`ArrowDeviceArray`, device type Metal) for device arrays |

Names carry a prefix (`Host`, `Device`, `Arrow`) because a name that two directly imported
modules declare is unusable (F15). The scan already has a `Schema`.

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
| A core trait with drivers in separate modules, one of them GPU-only (E2) | [probes/engines/executor/](../probes/engines/executor/) | works: the CPU-only program compiles with no machine file; the GPU program runs both drivers through one generic `collect<E : Executor>` and they agree on 1,000 words (flat, AST, `-O3`, `VX_METAL=0`) |
| A tensor moved from GPU to CPU memory can leave its scope | [repros/transferred_tensor_leaves_its_scope.vx](../repros/transferred_tensor_leaves_its_scope.vx) | yes, since Vx `92adf25c94fe`: it was SIGABRT when dropped, on both code generators (F18, fixed) |
| A kernel can write where a tensor says, if the host made the places disjoint | [repros/across_blocks_indexed_write.vx](../repros/across_blocks_indexed_write.vx) | no: E6032, "an index of the write must fix `g`" (F19, [Vx#3450](https://github.com/vx-lang/Vx/issues/3450)). So no threadgroup per page and no scatter (R9) |
| One lane per output row, finding its page by a search | [probes/engines/row_per_lane.vx](../probes/engines/row_per_lane.vx) | works: 328 words over 5 pages (one empty) agree with the CPU, on Metal and with `VX_METAL=0` |
| Chunk bytes to each engine with no copy (E1) | [probes/engines/chunk_bytes.vx](../probes/engines/chunk_bytes.vx) | see E1 below |
| The view of the file that `GpuExecutor::run` transfers is not copied, at any batch | [probes/engines/view_per_batch.vx](../probes/engines/view_per_batch.vx) | works: every transfer of a view from a `*const u8`, the first and every later one, is "made a buffer of N bytes for a batch", the mapping's own pages. A round trip over 64 MiB took 1.6 to 3.5 ms against 0.2 to 0.8 ms over 1 KiB, the cost of wrapping the pages at each wait |
| A generic `Batches<E : Executor>` can implement `core::iter::Iterator` with an item from `E::Output` | [probes/batches_iterator.vx](../probes/batches_iterator.vx) | works: `next()`, `for`, the default `count()`, on both code generators; with a GPU tensor in the item, also on Metal and with `VX_METAL=0` |

## Experiments

| # | Question | Result |
|---|---|---|
| E1 | How do the chunk's bytes become a tensor with no copy? | Done, below. |
| E2 | Does an `Executor` trait with an associated `Output` type, implemented in a module that only GPU builds import, compile and dispatch? | Yes (evidence table). R4 stands. |
| E3 | GPU against CPU time for decode and filter, by chunk size, with first-use compilation apart | Open. E1 gives the first point. |

### E1: chunk bytes to each engine

`probes/engines/chunk_bytes.vx`, `-O3`, Apple M4 Pro, 64 MiB (16,777,216 INT32 words). The
kernel was compiled before timing. Each time is the median of 5 runs. Every run decoded the
CPU's words.

| Way | Time | Copies (`VX_DISPATCH_VERBOSE=1`) |
|---|---|---|
| CPU, from `tensor_view_1d` of the `Vec`, into a tensor made before | 1 ms | none |
| GPU, `transfer` of the `Vec`'s view | 19 ms | the input, and the output back to CPU memory |
| GPU, `transfer` of a view of the mapped file at a page | 18 ms | the output only, the first time; later views of the same bytes are copied ("two tensors of the same bytes need two copies") |
| GPU, `transfer` of a view of the mapped file 100 bytes in | 19 ms | the input (it does not start on a page), and the output |

The kernel itself takes 0.9 to 1.3 ms of each GPU time. The rest is making 64 MiB buffers and
copying the output to CPU memory.

What this decides:

- **CPU driver:** a `tensor_view_1d` of the chunk's `Vec` gives layer 2 its tensor with no copy.
  The 1 ms here, against 7 ms for `decode_chunk` (`benchmarks/decode_speed.vx`), suggests that
  `decode_chunk`'s time is mostly allocating its output, not decoding. Measure that before
  tuning the decoder.
- **GPU driver:** Parquet chunks do not start on pages, and neighbours share pages, so one view
  per chunk would copy. Instead, map the file once and transfer one page-aligned view of all of
  it, with no copy. Kernels then read each span at its file offset. Tensor indices are 32-bit,
  so a file of 2 GiB or more needs several page-aligned windows that do not overlap (R8).
  Rechecked for `batches`, which transfers that view at every batch
  (`probes/engines/view_per_batch.vx`, Vx `d0d9d25d5c98`): the driver's view, made from a
  `*const u8` and passed by reference, is read in place every time, not copied. The table's
  "later views of the same bytes are copied" is the path of a view moved into `transfer`
  (`vx_metal_map_copy`), which never gives the same pages twice, even after the first tensor
  is freed. The driver does not take that path.
- **Choosing the engine:** on this unified-memory Mac, a plain INT32 decode that ends in CPU
  memory is about 18 times faster on the CPU. The GPU pays off only when the work per byte is
  larger (filters with compaction, decompression, dictionaries) or the result stays on the GPU
  for a GPU consumer. `Auto` must measure this per workload (E3), not assume it.

## Order of work

1. Done: layer 1 and 2 refactor. `decode_chunk` is `pages_of` (layer 1) and the element
   functions of `src/values/plain.vx` (layer 2). The same tests pass, the speed is unchanged, and the
   same functions run in a Metal kernel.
2. Done: `arrow` with host arrays, and `exec::cpu`: decode, select and gather. `collect` on CPU
   matches every reference ([DECODE.md](DECODE.md) steps 2 and 3).
3. `exec::gpu` and device arrays: the same tests on Metal and with `VX_METAL=0`.
   - Done (3a): the work list on the host, read from one mapping of the file; the CPU driver
     decodes from it.
   - Done (3b): `GpuExecutor` without the filter: one view of the mapped file, read in place
     with no copy (E1), the spans as device tensors, one decode launch per column, device
     arrays and `to_host()`.
   - Done (3c): the filter on the GPU: mask, `select_rows`, then decode at the selected rows.
   - [TODO.md](TODO.md) tracks each step under "Decode the supported pages", Apple GPU.
4. `batches(engine, memory_budget)`, export to Arrow C, `Auto`.
   - Done (4a): `batches` on both drivers, with `Executor::cost`, packing of whole row groups
     to the budget, `OverBudget`, and Hardwood's failure point ([BATCHES.md](BATCHES.md)).
   - Export to Arrow C and `Auto` are open.
