# Vinyl

*A Parquet reader, and later writer, written in [Vx](https://github.com/vx-lang/Vx).*

Vinyl reads Parquet files on the CPU and on the Apple GPU through one scan API: choose
columns, add a filter, then collect a table or read it in batches within a memory budget. A
file it cannot read is refused with the reason and the byte offset, and a scan forced onto the
GPU is never quietly run on the CPU instead.

The current release is [0.1.0-alpha](https://github.com/minzyfox/vinyl/releases/tag/v0.1.0-alpha).

## What it reads

{{#include ../README.md:engines}}

A column outside this table (a string, say) is refused only when a scan reads it, so a scan
that skips it works.

## Example

The `vinyl` program reads a file from the command line:

```sh
build/vinyl schema measurements.parquet
build/vinyl scan measurements.parquet --select sensor_id,temperature --filter 'temperature > 20'
build/vinyl explain measurements.parquet --filter 'temperature > 20'
build/vinyl scan measurements.parquet --batches 16m --limit 5
```

[Getting started](getting-started.md) shows how to build it.

## Status and limitations

Vinyl is alpha software. It reads the numeric columns of the files that pyarrow and Polars write
with their default settings, on the CPU. It does not yet read strings or other types, V2 data
pages, other encodings or codecs, or nested schemas, and it does not write Parquet. The Apple
GPU reads only required, uncompressed `PLAIN` columns. [The plan](TODO.md) lists the work that
remains, and [Benchmarks](BENCHMARKS.md) has the first measurements against pyarrow and Polars.

## Documents

- [Getting started](getting-started.md): build Vinyl and run the `vinyl` program.
- [Architecture](ARCHITECTURE.md): the goals and the planned API.
- [Engines](ENGINES.md), [Page decode](DECODE.md), [Thrift](THRIFT.md) and
  [Batches](BATCHES.md): how a scan is read.
- [Benchmarks](BENCHMARKS.md): data reads next to pyarrow and Polars.
- [Plan](TODO.md): the milestones and their items.
- [Friction log](FRICTION.md): the gaps in Vx that the reader ran into.
- [References](references/README.md): notes on other Parquet readers and the format.

## Getting help

Questions and bug reports go to the
[issue tracker](https://github.com/minzyfox/vinyl/issues).
