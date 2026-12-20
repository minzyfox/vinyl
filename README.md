# Vinyl

A Parquet library written in [Vx](https://github.com/vx-lang/Vx), for reading and, later, writing
Parquet files. Reads are meant to run the same scan on the CPU and the Apple GPU. The documents
in `docs/` are also published as a book at <https://minzyfox.github.io/vinyl/>.

> **Status: alpha.** Vinyl reads the numeric columns of the Parquet files that pyarrow and
> Polars write with their default settings: flat `INT32`, `INT64`, `FLOAT`, `DOUBLE` and
> `BOOLEAN` columns, required or optional, `PLAIN` or dictionary-encoded, uncompressed, Snappy
> or ZSTD. It selects columns, filters on one comparison, and collects a table or streams
> batches, on the CPU. The Apple GPU reads only required, uncompressed `PLAIN` columns, which no
> default writer produces. A column outside that (a string, say) is refused with a reason, and
> only when a scan reads it, so a scan that skips it works. The table below says what each
> engine reads; [docs/TODO.md](docs/TODO.md) holds the plan beyond the alpha.

## What Vinyl is meant to be

- Fast Parquet reads for full scans, selective reads and small files, on CPU and GPU.
- Parquet writing, once reading is in place.
- A small API: choose columns, add a filter, then collect a table or stream bounded batches.
- One scan API for every engine. Apple GPU (Metal) comes first; other GPUs come later.
- Safe on untrusted input. Malformed files and unsupported features give clear errors, and a
  forced GPU scan reports what it cannot do instead of quietly falling back to the CPU.
- A workload that drives Vx. When Vinyl finds a gap in the language, compiler or standard
  library, the gap is fixed in Vx or logged in [docs/FRICTION.md](docs/FRICTION.md), rather than
  hidden in foreign code.

The intended API (the syntax is not settled):

```text
scan = parquet.scan("measurements.parquet")
    .select(["sensor_id", "temperature"])
    .filter(col("temperature") > 20.0)

scan.schema()                    // column names and types
scan.explain(engine = apple_gpu) // the planned work
scan.collect(engine = cpu)       // a host table
scan.batches(engine = apple_gpu, memory_budget = budget)
```

## Current state

The first milestone reads local files with required, flat `INT32` and `FLOAT` columns, `PLAIN`
encoding, uncompressed V1 data pages, and any number of pages and row groups, with column
selection and one comparison filter. The alpha's first type step adds `INT64`, `DOUBLE` and
`BOOLEAN` columns of the same kind, on both engines: the Apple GPU compares `DOUBLE` values by
their bits, as Metal has no `double`. Step A3 adds optional columns of each type on the
CPU: their RLE/bit-packed definition levels become Arrow validity bitmaps, a null never matches
a filter, and the command-line program prints `null`. The Apple GPU refuses optional columns
until it decodes the levels. Step A4 adds dictionary encoding on the CPU: a dictionary page,
then `RLE_DICTIONARY` or `PLAIN_DICTIONARY` pages of checked indexes, and `PLAIN` pages once a
writer's dictionary outgrows its limit; a filter compares each dictionary entry once. The Apple
GPU refuses dictionary-encoded columns until it decodes the indexes. Step A5 adds Snappy, the
codec pyarrow uses by default, on the CPU: a decoder written in Vx decompresses each page while
the pages are walked, with every size checked against the page header and the chunk's metadata
before anything is allocated. Step A5b adds ZSTD, the codec Polars uses by default, the same
way: a decoder in Vx, adapted from securl's. The Apple GPU refuses compressed columns until
milestone 3. Step A7 checks the alpha against tables that pinned pyarrow and Polars write with
default settings, numeric and with a string column that a scan skips: every query matches
pyarrow's through `collect` and `batches` on the CPU.

What each engine reads:

<!-- ANCHOR: engines -->
| | CPU | Apple GPU |
|---|---|---|
| `INT32`, `INT64`, `FLOAT`, `DOUBLE`, `BOOLEAN` | Yes | Yes |
| Required columns | Yes | Yes |
| Optional columns (definition levels, nulls) | Yes | Refused |
| `PLAIN` values | Yes | Yes |
| Dictionary encoding (`RLE_DICTIONARY`, `PLAIN_DICTIONARY`) | Yes | Refused |
| Uncompressed chunks | Yes | Yes |
| Snappy and ZSTD chunks | Yes | Refused |
| V1 data pages, any number of pages and row groups | Yes | Yes |
| Strings and other types, V2 pages, other encodings and codecs, nested schemas, encryption | Refused | Refused |
| Default files of pinned pyarrow 26.0.1 and Polars 2.2.0, numeric columns | Yes | Refused (each column is compressed, and most are optional or dictionary-encoded too) |
<!-- ANCHOR_END: engines -->

A refused column is refused at plan time, with the file offset of what uses the feature; a
forced GPU scan is never run on the CPU instead.

| Area | State |
|---|---|
| File input, footer, Thrift compact protocol | Done |
| Schema, row group, column chunk and page metadata | Done |
| `scan`, `select`, `filter`, `schema()`, `plan`, `explain()` | Done |
| Refusing unsupported columns that a scan reads | Done |
| Decoding a column chunk's `PLAIN` and dictionary-encoded pages on CPU | Done |
| Snappy and ZSTD decompression on CPU | Done |
| Row selection and `collect` on CPU, into Arrow-layout host arrays | Done |
| Apple GPU execution: decode, filter and `collect` into device arrays | Done ([docs/ENGINES.md](docs/ENGINES.md)) |
| `batches` under a memory budget, on CPU and Apple GPU | Done ([docs/BATCHES.md](docs/BATCHES.md)) |
| The `vinyl` command-line program | Done (below) |
| Arrow C Data Interface export | Not started |
| Benchmarks against pyarrow and Polars | First data-read table ([docs/BENCHMARKS.md](docs/BENCHMARKS.md)) |

Later milestones add more types, V2 pages, and the GPU half of nullable and dictionary
columns; then compression; then strings, more encodings and logical types; then statistics,
page pruning and parallel scheduling. Writing follows reading. [docs/TODO.md](docs/TODO.md) holds the plan of every item, and a GitHub
issue tracks each one's status: each milestone has a
[tracking issue](https://github.com/minzyfox/vinyl/issues?q=is%3Aissue+label%3Atracking) whose
sub-issues are its items.

## Building

<!-- ANCHOR: building -->
Vinyl is built with a pinned revision of the Vx compiler (`vx-revision.txt`). One build of
that revision is shared with the other projects that pin it, in `$VX_SNAPSHOT` (default
`~/dev/vx-snapshot`, which has its own `vx-revision.txt` and `build.sh`):

```sh
$VX_SNAPSHOT/build.sh      # once, and after the snapshot's vx-revision.txt changes
scripts/test-all.sh        # Vx tests, the corpus walk, Python fixture tests, and the CLI tests
scripts/test-all.sh --fast # the flat code generator only
scripts/test-gpu.sh        # the Apple GPU driver's tests, on Metal and on its CPU copy
```

`scripts/vxc` runs the compiler. `scripts/vx-dir.sh` chooses the build, and prints it when run:

1. `$VX_DIR`, when it is set.
2. the snapshot, when it was built at the revision in this repository's `vx-revision.txt`.
3. `.vx/` in this repository. `scripts/build-vx.sh` clones and builds the pinned Vx there (from
   `$VX_REPO`, default `~/dev/vx`). Use it when the snapshot is missing or pins another revision.

Both build scripts also build `libvx_solver` beside `vxc`. Since Vx `06d0dc17338b` the prover
answers contract queries with the solver written in Vx, which `vxc` loads from that library;
without it every contract fails to prove (`VX_SOLVER=z3` chooses z3 instead).

When you move the pin, move the snapshot's pin and every project's pin together; a project
whose pin differs from the snapshot needs its own build.

The Python tests need pyarrow 26.0.1 and polars 2.2.0, through `uv` or `$VINYL_PYTHON`. The Apple GPU tests
(`scripts/test-gpu.sh`) and probe (`scripts/probe-apple-gpu.sh`) run separately and need Apple
silicon.
<!-- ANCHOR_END: building -->

## The `vinyl` program

<!-- ANCHOR: cli -->
`scripts/build-cli.sh` builds `build/vinyl`: with the Apple GPU driver on a Mac with Apple silicon,
without it elsewhere (`--cpu` and `--gpu` choose).

```sh
build/vinyl schema fixtures/generated/multi_page_groups.parquet
build/vinyl explain fixtures/generated/multi_page_groups.parquet --filter 'value > 20' --engine apple_gpu
build/vinyl scan fixtures/generated/multi_page_groups.parquet --select value,id --filter 'value > 20'
build/vinyl scan fixtures/generated/multi_page_groups.parquet --engine apple_gpu --batches 8k --limit 5
```

`scan` prints the first 20 rows (`--limit N` or `--limit all` for others), then the row count and
the time the scan took. A filter is `column op value`, with `==`, `!=`, `<`, `<=`, `>` or `>=`; the
value takes the column's type. `--batches BUDGET` reads the scan in batches within that many
bytes (`64k`, `16m`). A file that Vinyl cannot read exits 1 with the reason and the byte offset; a
wrong command line or request exits 2. `scripts/test-cli.sh` checks the program's output for each
case in `tests/cli/cases.txt`; `scripts/test-all.sh` runs it, and `scripts/test-gpu.sh` runs it
again with the GPU driver.
<!-- ANCHOR_END: cli -->

## Layout

| Path | Contents |
|---|---|
| `src/` | The reading code, one directory per layer ([ENGINES.md](docs/ENGINES.md#layers)): the scan API in `scan.vx`; `file/` for input, footer, Thrift, metadata, support checks, pages and the work list; `values/` for element functions; `exec/` for the CPU and GPU drivers; Arrow arrays in `arrow.vx` |
| `cli/` | The `vinyl` command-line program: `app.vx`, and a `main` for each build |
| `tests/` | Vx tests, the corpus manifest, the Python fixture tests, and the command-line cases |
| `fixtures/` | Small generated Parquet files with reference output |
| `probes/`, `repros/` | Vx feature probes, and minimal reproductions of Vx issues |
| `benchmarks/` | Micro-benchmarks for footer parsing and decoding, and the data-read benchmarks against pyarrow and Polars |
| `book.toml`, `www/` | The site: an mdBook of `docs/` (`mdbook build`, into `build/site/`), deployed by `.github/workflows/pages.yml` |
| `docs/` | [Architecture](docs/ARCHITECTURE.md), [engines](docs/ENGINES.md), [decode](docs/DECODE.md), [Thrift](docs/THRIFT.md), [batches](docs/BATCHES.md), [benchmarks](docs/BENCHMARKS.md), [plan](docs/TODO.md), [friction log](docs/FRICTION.md) |

## License

Vinyl is licensed under the [Apache License, Version 2.0](LICENSE).
