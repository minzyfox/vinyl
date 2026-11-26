# Friction log

Each entry is one thing in Vx that made the reader harder to write, slower, or less safe.
Each entry records the original reproduction and the status at the pinned revision.
Open items come first; resolved entries are archived under [FIXED](#fixed).
Historical measurements retain their original revision; they are not current benchmarks.

Run a probe or a reproducer with the pinned compiler:

```sh
scripts/build-vx.sh                      # once, and after vx-revision.txt changes
scripts/probe.sh                         # every probe in probes/, on both code generators
VX_FLAT_DBG=1 scripts/vxc --run repros/<file>.vx
```

## Open items

Rechecked at Vx `f6870935d3d7` (2026-11-26)

| Entry | Status at the pinned revision |
|---|---|
| F2: `Vec::get` / `set` overhead | Still present: `set` 4.3x and `get` 7.5x the raw-pointer time in this recheck (4.4x and 6.4x at `76d68d306ed4`). |
| F3: `Vec` sizes and buffer methods | Partly addressed: `Vec::zeroed` and `Vec::extend_from_raw` size and fill a buffer in one step. Lengths are still `i32`; `reserve`, `set_len` and `resize` are absent. |
| F5: `i32` range-loop optimization | Still present: the `i32` `for` retains its assertion and does not vectorize. |
| F6: Metal subnormal FLOAT comparisons | Native comparisons flush subnormal inputs on Metal; all six bit-based IEEE predicates are implemented and verified. |
| F7: File open/read errors | Mostly addressed: `File::open`, `read` and `write` return `Result<_, FileError>`. `seek` still gives -1 with no error code; most failure categories become `Os(code)`. Vx#1341. |
| F8: Bounded byte slices | `&[u8]` does not parse; `Vec::as_slice` carries no length. |
| F9: Shared `MAP_FAILED` helper | Partly addressed: `File::map` maps a whole file, returns `Result<Mapping, FileError>` and unmaps on drop. Raw `mmap` still has no failure helper, and the Vx#714 comments are stale. Vx#3547. |
| F10: Duplicate mapping declarations | Importing both `std::fs` and `std::mmap` and calling `mmap` fails on the AST generator, and so does a program that declares a bridge call `std::fs` now declares. Vx#3547. |
| F12: Hexadecimal integer literals | Absent: `0x15` does not parse, with or without a suffix. Write decimal. No Vx issue yet. |
| F13: `Result` with a large error type | A non-inlined call returning a `Result` with a 40-byte error costs about 11x a plain return (Rust: 3x, the same as a small `Result`); the Thrift skip runs at 54 MB/s, and 13x faster with a sticky error flag. No Vx issue yet. |

### F2. Still present: `Vec::get` and `Vec::set` are much slower than a raw pointer at `-O3`

- **Original revision:** `df51035d`
- **Reproducer:** `probes/vec_hot_loop.vx` (50 million `i64` values)
- **Rechecked at `f6870935d3d7`:** medians of five sequential `-O3 --run` runs,
  in milliseconds. All runs report `sums agree`.

  | Operation | `Vec` method | Raw pointer | Ratio |
  |---|---|---|---|
  | Fill | `set` 56 | 13 | 4.3x |
  | Sum | `get` 45 | 6 | 7.5x |

  Median `push` time was 92 ms. This probe fills a fresh allocation with `push`
  before the other loops; it does not rerun the separate Rust/fresh-buffer comparison
  below. Since `76d68d306ed4`, `std/vec.vx` only marks its functions `pub` (and `vec_grow`
  private) and wraps `grow` and `dealloc` in `unsafe`; `vec_check_index` still
  prints the index and length and then panics. Earlier runs of the same probe:
  `76d68d306ed4` measured `set` 57 / 13 (4.4x), `get` 45 / 7 (6.4x) and `push` 91 ms;
  `a488cc3d976e` measured `set` 51 / 13 (3.9x), `get` 45 / 6 (7.5x) and `push` 91 ms;
  `7fb49be57b0e` measured `set` 38 / 7 (5.4x), `get` 34 / 4 (8.5x) and `push` 74 ms.
  The ratios move with the raw-pointer time from run to run, so the change does not by
  itself mean `get` and `set` got faster or slower.
  The detailed inline costs below are from the original investigation and were not
  remeasured.
- **Expected:** `get` and `set` in a counted loop cost about the same as a raw pointer, as
  in Rust or C++.
- **Original measurements** (`df51035d`, `-O3`, milliseconds):

  | Operation | `Vec` method | Raw pointer | Ratio |
  |---|---|---|---|
  | Fill | `set` 51 | 14 | 3.6x |
  | Sum | `get` 45 | 7 | 6.4x |

- **`push` is not part of this problem.** The probe first showed `push` at 94 ms. That
  run paid for mapping a fresh 400 MB buffer, and it was the first loop in the process. A
  fair comparison (median of 5 runs, 50 million `i64`) puts Vx at parity with Rust:

  | Loop | Vx `-O3` | Rust `-O3` |
  |---|---|---|
  | raw write, fresh buffer | 30 | 31 |
  | raw write, mapped buffer | 12 | 13 |
  | `push`, fresh or mapped buffer | 37 | 44 |

  `push` is inlined, and its growth path (`vec_grow`) stays out of line. `push` is slower
  than a raw write in both languages, because it stores the length and checks the capacity
  on every element, and a loop of `push` calls is not vectorized.

- **Original cause investigation:** LLVM does not inline `get` and `set`: "too costly to inline (cost=590,
  threshold=525)". Their fast path is two compares and a load. The cost is the failure path
  of `vec_check_index`: `eprintln!` with two numbers plus `panic`, which Vx expands in place
  into 15 calls (`print_str`, `print_i64`, `vx_print_to_stderr`) and `abort`. With those 15
  calls removed by hand from the IR, the cost is 25, `get` is inlined, and the loop is
  vectorized. The decision is made on target-independent IR, so it is not specific to the
  Mac.
- **What else was measured** (inline cost of a small function with one check, threshold
  525):

  | Check | Lowered to | Cost | Inlined |
  |---|---|---|---|
  | none | — | -35 | yes |
  | `assert(c, "msg")` | `write` + `abort` | 45 | yes |
  | integer `/` (zero check) | `write` + `abort` | 145 | yes |
  | `panic("msg")` | 9 print calls + `abort` | 315 | yes, but uses 60% of the budget |
  | `Vec::get`, `Vec::set` (`eprintln!` + `panic`) | 15 print calls + `abort` | 585–590 | no |
  | `Vec::push` (panics are in `vec_grow`, not inlined) | call to `vec_grow` | 80 | yes |

  So `assert` and division are cheap. `panic` is expensive, and `panic` plus `eprintln!`
  is too expensive. Vx has no `#[cold]` or `#[inline(never)]`, so the library cannot move
  the failure path out of line by itself.
- **Workaround:** in decode loops, write through `as_mut_ptr()` in `unsafe`, after one
  check of the whole range. Use `while` loops, not `for` over `i32` (see F5).
- **Issue:** [Vx#3268](https://github.com/vx-lang/Vx/issues/3268)
- **Suggested change:** lower `panic` (with its formatted message) to one call to an
  out-of-line runtime function that is `noreturn`, `cold` and `noinline`, as Rust's
  `panic_bounds_check` does. Then a bounds check costs one compare and one branch.

### F3. Partly addressed: `Vec` uses `i32` for lengths and indices, and has no `reserve` or `set_len`

- **Original revision:** `df51035d`
- **Rechecked at `f6870935d3d7`:** source inspection; `std/vec.vx` adds no methods
  and no wider lengths since `a488cc3d976e` (only `pub` and `unsafe` markings). Two methods added before that cover sizing
  and filling an output once:
  - `unsafe fn zeroed(len : i32) -> Vec<T>` makes `len` zeroed elements with one
    allocation and one fill.
  - `unsafe fn extend_from_raw(&mut self, src : *const T, count : i32)` appends
    `count` values with one copy and grows at most once.

  Lengths, capacities and indices are still `i32`. `reserve`, `set_len`, `resize`
  and a bounded `extend_from_slice` (which needs F8) are still absent. The safe
  `File::read` (F7) reads into a `Vec<u8>`, so one call reads less than 2^31 bytes.
- **Reproducer:** `stdlib/std/vec.vx` in Vx: `with_capacity(capacity : i32)`,
  `len() -> i32`, `get(index : i32)`.
- **Expected:** lengths of 2^31 and more. A Parquet column of a large file can have more
  than 2^31 bytes (for example the data buffer of a string column).
- **Actual:** a `Vec` cannot hold 2^31 elements or more. There is also no `reserve`,
  `resize`, `set_len` or `extend_from_slice`, which a decoder uses to size an output once and
  fill it with a copy.
- **Workaround:** allocate large buffers with `malloc` through FFI, in an owning type with
  `Drop`. Check every size against 2^31 until then. Below 2^31, use `Vec::zeroed` for
  a decode output and `extend_from_raw` for bulk copies, instead of `push` in a loop.
- **Issue:** [Vx#3271](https://github.com/vx-lang/Vx/issues/3271), open.
- **Suggested change:** `i64` lengths and indices, and the four methods above.

### F5. Still present: `for i in 0..n` over `i32` keeps checks that a `while` loop removes, and does not vectorize

- **Original revision:** `df51035d`
- **Rechecked at `f6870935d3d7`:** the table below still holds with LLVM 22,
  targeting `arm64-apple-macosx` / `apple-m1`. All four functions return `523776`
  with both code generators and with `-O3`; correctness alone does not expose this gap.
- **Reproducer:** `probes/range_check_elimination.vx`, with `assert(i < n, ..)`
  inside each loop. To inspect optimization (LLVM tools must be on `PATH`):

  ```sh
  scripts/vxc -O3 --emit-llvm probes/range_check_elimination.vx > /tmp/range.mlir
  mlir-translate --mlir-to-llvmir /tmp/range.mlir > /tmp/range.ll
  opt '-passes=default<O3>' -mtriple=arm64-apple-macosx -mcpu=apple-m1 \
    -S /tmp/range.ll -o /tmp/range-opt.ll
  ```

  Inspect `for_i32`, `while_i32`, `for_i64` and `while_i64` in the output.
  Only `for_i32` retains a call to `abort`; the other three contain vector loads.

  | Loop | Check removed | Vectorized |
  |---|---|---|
  | `for i in 0..n`, `i32` | no | no |
  | `while i < n`, `i32` | yes | yes |
  | `for i in 0..n`, `i64` | yes | yes |
  | `while i < n`, `i64` | yes | yes |

- **Expected:** the `for` loop optimizes as well as the `while` loop. `i < n` is always true
  in `0..n`, so LLVM removes the check.
- **Actual:** a `for` over an `i32` range is lowered to an `i64` counter that is truncated to
  `i32` at each use, inside an extra inner loop of one pass. After the truncation, LLVM
  cannot prove `i < n`. The check stays, and a possible `abort` in the loop stops the
  vectorizer.
- **Workaround:** use `while` loops or `i64` indices in hot loops.
- **Issue:** [Vx#3269](https://github.com/vx-lang/Vx/issues/3269)
- **Suggested change:** lower a `for` over an `i32` range with an `i32` counter (or add the
  range facts that LLVM needs), and with one loop, not two.

### F6. Native Metal FLOAT comparisons flush subnormal inputs

- **Revision / hardware:** `76d68d306ed4`, Apple M4 Pro, actual Metal dispatch;
  rechecked unchanged at `f6870935d3d7`.
- **Reproducer:** `repros/apple_gpu_subnormal_compare.vx`:

  ```sh
  VX_DISPATCH_VERBOSE=1 scripts/vxc --host default \
    --machine .vx/fleet/m4-uma.vx --run repros/apple_gpu_subnormal_compare.vx
  ```

- **Expected:** the smallest positive IEEE f32 (`from_bits(1)`) is greater than zero;
  print `positive subnormal > 0: 1`.
- **Actual:** prints `positive subnormal > 0: 0`. Plain decoding preserves the bits,
  but native comparison does not preserve this predicate's result. The backend's
  CPU copy also enables flush-to-zero; agreement with it alone cannot validate
  Parquet semantics. This is documented in Vx's
  [GPU backend contract](https://github.com/vx-lang/Vx/blob/7fb49be57b0ed8a7bb1f2302fabea8d0d8cd708c/docs/gpu_backends.md).
- **Workaround implemented:** `src/float_compare.vx` provides `f32_bits_eq`,
  `f32_bits_ne`, `f32_bits_lt`, `f32_bits_le`, `f32_bits_gt` and `f32_bits_ge`.
  Both operands are encoded `u32` words, so an arbitrary binary32 filter constant
  never passes through a floating-point operation. NaNs are unordered (`!=` is
  true and the other five predicates are false); signed zeros compare equal.
  Integer sign/magnitude ordering handles normal and subnormal values and infinities.
  Functions are pure and callable on `Topology::Any` (CPU and device).
- **Usage:** compile with `--package vinyl=src`, import `vinyl::float_compare`, and
  call, for example, `f32_bits_gt(value_bits, constant_bits)`. Preserve encoded bits
  before arithmetic; these helpers cannot recover values already flushed to zero.
- **Validation:** `scripts/probe-apple-gpu.sh` generates independent expectations
  with Python's native value comparisons (`struct` binary32 values widen exactly
  to binary64). It checks 2,320 operand/constant pairs and all six predicates on
  the ordinary CPU path and inside a placed kernel. The fixture includes every
  pair of 28 edge patterns, plus seeded random, equal and adjacent pairs. It covers
  both signs, subnormal/normal boundaries, signed zeros, infinities and multiple
  NaN payloads (including signaling encodings). All pass with flat `-O0`, AST `-O0`
  and flat `-O3`, each on actual Metal and its CPU fallback. Deliberately breaking
  NaN handling, signed-zero equality or negative ordering fails the oracle check.
- **Status:** mitigated in Vinyl; the native backend limitation remains open.
  The scan probe now uses the shared helper for both `> 20` and `> 0`. Integrate
  these predicates into the actual reader when implementing filters. This does
  not emulate general floating-point arithmetic or define nullable-column behavior.
- **Issue:** related to [Vx#2650](https://github.com/vx-lang/Vx/issues/2650), closed by
  [#2751](https://github.com/vx-lang/Vx/pull/2751). That fix makes the CPU copy of a
  kernel flush subnormals too, so both devices give the same bits. The GPU flush is
  accepted and documented. No open issue asks for IEEE subnormal comparisons on Metal.

### F7. Mostly addressed: `File` now has fallible open, read and write; `seek` does not

- **Original revision:** `a488cc3d976e`, macOS arm64. There `File::open` returned an
  opaque `File` even for a missing path, `File::read` returned zero both at EOF and on
  error, and `seek` returned -1 on failure without a native error code.
- **Fixed in part by:** [Vx PR #3845](https://github.com/vx-lang/Vx/pull/3845), merged
  2026-11-24. At `76d68d306ed4`, `std::fs` has:
  - `File::open(_files : &Files, path : &String, mode : OpenMode) -> Result<File, FileError>`.
    The `Files` right comes from `fn main(root : Root)` (`std::root`); a library gets it
    only as a parameter.
  - `File::read(&mut self, buffer : &mut Vec<u8>) -> Result<u64, FileError>` and
    `File::write(&mut self, buffer : &Vec<u8>) -> Result<u64, FileError>`. The `Vec`
    length bounds the transfer, so neither needs `unsafe`. `Ok(0)` is EOF.
  - `enum FileError { BadPath, NotFound, PermissionDenied, NotInFolder, Os(i32) }`.
  - `Folder::open(&Files, &String)`, then `open_file` and `open_folder`, which only open
    names inside the folder. An absolute name, a `..` part or a symbolic link gives
    `NotInFolder`.
  - The old raw methods, renamed: `open_c_str`, `read_raw` and `write_raw`.
- **Probes:** `probes/file_input/safe_api.vx` checks the safe API, and
  `probes/file_input/io.vx` the raw one. `scripts/probe-file-input.sh` runs both on the
  flat and AST generators and at `-O3`; all pass. A read gives 4 bytes starting with
  `P`, a read at the end gives `Ok(0)`, a missing path gives `NotFound`, a read through a
  write-only `/dev/null` handle gives `Os(9)` (EBADF), and a `../` name in a `Folder`
  gives `NotInFolder`.
- **Rechecked at `f6870935d3d7`:** the probes pass unchanged. `seek` now takes
  `&mut File` in place of `*mut File` (Vx PR #3894), so it needs no raw pointer; its
  result is unchanged. `file_error` is unchanged.
- **Still missing:**
  - `seek` still gives -1 on failure, with no error code. [Vx PR
    #3613](https://github.com/vx-lang/Vx/pull/3613) (`OpenOptions`, `seek_to`) is open.
  - `FileError` drops most of the bridge's categories. Only bridge statuses 1
    (`NotFound`), 2 (`PermissionDenied`) and 13 (`NotInFolder`) have their own variant.
    Every other status, including -1 (invalid argument with no OS error) and the
    categories 3 to 12, becomes `Os(native_code)`. `has_native_code` is ignored, so
    `Os(0)` does not say which failure it was. See `file_error` in
    [`stdlib/std/fs.vx`](https://github.com/vx-lang/Vx/blob/f6870935d3d700f420e8da266cf4f0e7d721cf67/stdlib/std/fs.vx).
  - `read` always writes from the start of the `Vec`, so a loop that fills a buffer
    in parts needs a second buffer and a copy. There is no `read_exact`. One call reads
    less than 2^31 bytes (F3).
  - `String` has no safe constructor from a literal. A path needs
    `unsafe { String::from_c_str("..") }`. Since `f6870935d3d7`, `String::from_utf8(&v)`
    and `String::from_bytes(p, n)` (Vx PR #4103) make a `String` from bytes with no
    `unsafe`, so a path read from data does not need it.
- **Workaround:** use the safe API for opening and reading. Treat `Os(code)` as an
  unclassified failure and keep the code for the message. Read into a scratch `Vec` and
  copy into the output until reads at an offset are available. Keep the raw `seek` and
  check for -1.
- **Issue:** [Vx#1341](https://github.com/vx-lang/Vx/issues/1341), open. It asks for
  structured errors from open, read and write. It does not mention `seek`.

### F8. Byte slices do not carry a checked length

- **Revision:** `a488cc3d976e`; rechecked unchanged at `f6870935d3d7`.
- **Reproducer:** `repros/byte_slice_parameter.vx`. `&[u8]` fails parsing with
  `Expected type identifier`, on both code generators and with `-O3`.
- **Source check:** no `core::slice` module or library `Slice` implementation is
  shipped. `Vec::as_slice()` returns `&T`, pointing at the first element without
  a length; it is not a bounded borrowed view.
- **Workaround:** an explicitly borrowed pointer-plus-length byte view with
  checked indexing and subranges, retaining its backing owner. Check ranges with
  subtraction after validating the offset, rather than overflowing offset+length.
  This ownership/lifetime contract still needs implementation and verification.
- **Issue:** [Vx#534](https://github.com/vx-lang/Vx/issues/534), open at the recheck.
  The safe `File::read` (F7) takes a `&mut Vec<u8>` for its bounded buffer instead.
  [PR #1709](https://github.com/vx-lang/Vx/pull/1709) (fat slice references) is still a draft.

### F9. Partly addressed: `File::map` checks its own failure; raw `mmap` has no `MAP_FAILED` helper

- **Revision / host:** `a488cc3d976e`, 64-bit macOS; rechecked at `f6870935d3d7`.
- **New at `f6870935d3d7`:** [Vx PR #4007](https://github.com/vx-lang/Vx/pull/4007)
  adds `File::map(&self) -> Result<Mapping, FileError>`, which maps the whole file
  read-only. A failed map is a `FileError` (a write-only file gives `PermissionDenied`),
  so the caller never sees `MAP_FAILED`. A dropped `Mapping` unmaps the file, and it stays
  valid after its `File` closes. `Mapping` has `len() -> i64`, `byte(i)`, which stops the
  program for an index outside the file, and `as_ptr()`. An empty file gives a 0-byte
  `Mapping`. It does not map a range or an offset.
- **Probe:** `probes/file_input/io.vx` maps the first four bytes of a real fixture,
  checks its `P` byte, unmaps it and closes the stream. A zero-length mapping with
  an invalid descriptor returns a non-null `MAP_FAILED` value.
- **Actual:** `std::mmap` only declares `mmap`/`munmap`; `std::fs` repeats them.
  Neither provides a shared failure check. `std::mmap` and the `open_c_str` comment in
  `std::fs` still cite Vx#714 as preventing failure detection, but `core::ptr::eq`, `is_null` and `is_null_mut` work.
  [Vx#714](https://github.com/vx-lang/Vx/issues/714) is closed at the recheck.
- **Workaround verified:** compare with `core::ptr::eq(p as *const i8,
  unsafe { -1i64 as *const i8 })` on this 64-bit host. Null is a different value.
  An untyped `-1` in the probe did not produce the same pointer; use an explicit
  pointer-width sentinel. Do not dereference or unmap a failed result.
- **Workaround from `f6870935d3d7`:** map a whole local file with `File::map` and keep
  the `Mapping` as the owner of the bytes. Use the raw `mmap` check above only for a
  range mapping, which `File::map` does not offer.
- **Suggested change:** provide one host mapping-failure helper for raw `mmap` and update
  the stale comments (`std::mmap` and the `open_c_str` comment in `std::fs` still cite
  Vx#714). Keep platform flags, sizes and descriptor ownership in the input backend.
- **Issue:** [Vx#3547](https://github.com/vx-lang/Vx/issues/3547), open. It covers F9 and F10.

### F10. A second declaration of an extern that `std` declares breaks the AST generator

- **Revision:** `a488cc3d976e`; second case added at `76d68d306ed4`; both rechecked
  unchanged at `f6870935d3d7`. Vx PR #3996 makes the checker accept a call when any of
  the duplicate declarations is visible, but the AST generator still emits each one.
- **Reproducers:**
  - `repros/mmap_duplicate_imports.vx` imports `std::fs` and `std::mmap`, then calls
    `mmap`.
  - `repros/fs_duplicate_bridge_extern.vx` imports `std::fs` and declares
    `vx_file_try_read` itself. At `a488cc3d976e` `std::fs` did not declare it, and
    `probes/file_input/io.vx` declared it this way. At `76d68d306ed4` `std::fs` declares
    it for the safe `File::read` (F7).
- **Actual:** `--legacy-codegen --run` fails with `redefinition of symbol named
  'mmap'` (or `'vx_file_try_read'`) and MLIR verification failure. The default
  generator stays flat and runs both.
- **Workaround:** import only `std::fs`; it already declares both mapping operations
  and every file bridge call. Do not declare an extern that a `std` module you import
  already declares. Ordinary file and mmap checks then pass on both generators.
- **Suggested change:** share the declarations or deduplicate identical externs. Each
  new bridge call in `std` otherwise breaks programs that declared it before.
- **Issue:** [Vx#3547](https://github.com/vx-lang/Vx/issues/3547), open. It covers F9 and F10.

### F12. No hexadecimal integer literals

- **Revision:** `f6870935d3d7`, found while writing the Thrift reader.
- **Reproducer:** `repros/hex_integer_literal.vx`. `let a : u8 = 0x15;` fails to parse with
  `Unknown element type 'x15'`, on both code generators; `0xFFu32` fails the same way. The
  lexer has no radix prefixes (no `0x`, `0o` or `0b`).
- **Expected:** hex literals, as in Rust and C. Wire formats are specified in hex: Thrift type
  nibbles, Parquet magic numbers, bit masks.
- **Workaround:** decimal literals with the hex in a comment (`src/footer.vx` writes "PAR1" as
  `827474256u32`). Tests that need many byte sequences parse a hex string at run time
  (`hex("15 04 00")` in `tests/vx/thrift.vx`).
- **Issue:** none found. File one with the reproducer.

### F13. A `Result` with a large error type is slow when the call is not inlined

- **Revision:** `f6870935d3d7`, Apple M4 Pro, `-O3`.
- **Reproducer:** `probes/result_hot_loop.vx` (`scripts/vxc -O3 --run`). The same 20 million
  byte reads through a recursive (so not inlined) method that returns the value,
  `Result<u64, i32>`, or `Result<u64, BigError>`, where `BigError` has the shape of
  `ParseError` (40 bytes: a kind, an offset, two `Option<i32>` and a pointer), each through
  `?`. Medians of 5 runs, in milliseconds; all sums agree:

  | Return type | Time |
  |---|---|
  | `u64` | 12 |
  | `Result<u64, i32>` | 41 |
  | `Result<u64, BigError>` | 136 |

- **In the reader:** `benchmarks/thrift_footer_speed.vx` skips the 7.1 MB footer that
  `scripts/generate-wide-footer.py` writes (100 row groups x 1,000 columns) in 130 ms, 54 MB/s.
  pyarrow 26.0.1's `read_metadata` reads the file and decodes the same footer in 36 ms. A scratch
  copy of the skip that keeps a sticky error flag in the reader and returns plain integers
  (with slightly fewer checks) skips it in 10 ms.
- **Cause, from the IR:** a `Result<T, ParseError>` is lowered to `{ i32, { i64, [32 x i8] } }`,
  a tag and a byte-array union. After `opt -O3`, the recursive `CompactReader::skip_value` keeps
  195 `alloca`s, so the payload stays in stack memory rather than registers; LLVM's SROA pass
  does not split it, but why has not been traced. Each `?` also adds a "no match arm produced a
  value" abort path.
- **In Rust:** `probes/result_hot_loop.rs` is the same probe in Rust (rustc 1.94.0,
  `-C opt-level=3`, same machine). Medians of 5 runs, in milliseconds, next to Vx:

  | Return type | Rust | Vx |
  |---|---|---|
  | `u64` | 12 | 12 |
  | `Result<u64, i32>` | 40 | 41 |
  | `Result<u64, BigError>` (40 bytes in both) | 40 | 136 |
  | `Result<u64, Box<BigError>>` | 40 | — |

  A small `Result` costs the same in both, about 3x a plain return: the caller checks the tag
  after every call. Only the large error is slower in Vx; in Rust its size does not change the
  time of the success path.
- **Why Rust does not pay it, from rustc's IR:** Rust also returns the 40-byte `Result` through
  memory. The caller passes a pointer to a 40-byte slot (`sret`, as C returns a large struct),
  and the callee is left with one `alloca`. On success it writes only the tag and the `u64`, as
  two typed stores; the other 32 bytes are written only on the error path. So going through
  memory is not the cost. Vx's 195 `alloca`s and untyped 32-byte payload suggest that it copies
  the whole value on every return and every `?`. Which lowering step makes those copies has not
  been traced.
- **Rust practice for large errors:** keep the error small, often a `Box<E>` or a
  pointer-sized error such as `anyhow::Error`; Clippy's `result_large_err` lint warns from 128
  bytes. As the table shows, rustc does not need this for speed here.
- **Expected:** a `Result` lowered as Rust lowers it: the success path writes only the tag and
  the value, so a large error type costs nothing until an error happens, and `?` costs a
  compare and a branch.
- **What a fix gives Vinyl:** the probe's large-error case would drop from 136 ms to about
  40 ms. The per-call tag check remains, in Rust as well, so the sticky-error reader (10 ms on
  the wide footer) stays faster than per-value `Result` either way.
- **Workaround:** keep `Result` at struct boundaries and out of per-value reads: a reader with a
  sticky error (the first error is stored in the reader, later reads return 0 and stop every
  loop). See [THRIFT.md](THRIFT.md#measurements).
- **Issue:** none found. File one with the reproducer and the IR.

## Verification notes

Built the pinned compiler (`f6870935d3d7`, 2026-11-26, LLVM 22 from Homebrew `llvm@22`)
with `scripts/build-vx.sh` and reran all probes with the flat and AST generators and
with flat `-O3`, plus `scripts/probe-file-input.sh`, `scripts/probe-apple-gpu.sh`,
`scripts/test-vx.sh` and every reproducer. The result/error probe prints the same
values on all three runs and reports the flat path. The task probe gives equal sums
with one and four tasks (28 ms and 6 ms in the `-O3` run). The vector probe reports matching sums on every run.
Timings are local observations on Apple Silicon, not portable performance guarantees.

The pin moved from `76d68d306ed4` to follow Vx main (63 commits), which fixes F11 and
adds `File::map` (F9). A function, method or `extern` function with no `pub` is now
private to its file (Vx PR #3901; `pkg` makes one visible to its package, PR #3954). A
call from another file is E5005. So every function in `src/` that another file or a
test calls is now `pub fn`; file-local helpers (`truncated`, `open_error`, `local_file`,
`range_inside`, `read_some`, `end_too_early`, `f32_bits_cmp`) stay private. The
`ByteReader` methods are all `pub`, `read_i32_le` included.

The pin moved earlier, from `a488cc3d976e` to `76d68d306ed4`, for the new `std::fs` API (F7). `fn main() -> i32`
still works; only a `main` that opens files through the safe API needs `fn main(root :
Root) -> i32`. The raw `File` methods were renamed (`open` → `open_c_str`, `read` →
`read_raw`, `write` → `write_raw`), so `probes/file_input/io.vx` was updated, and it no
longer declares `vx_file_try_read` itself (F10).

GPU code now needs a declared machine: without `--host default --machine
.vx/fleet/m4-uma.vx`, `Memory::HBM` and `across blocks` are rejected (E6025, E6032).
The F6 command and `scripts/probe-apple-gpu.sh` already pass these flags.

## Apple GPU feasibility check (2026-11-16, rechecked 2026-11-26)

Checked Vx `7fb49be57b0e` on this Mac's **Apple M4 Pro, 20 GPU cores** using
`.vx/fleet/m4-uma.vx` for Apple GPU placement (its performance model describes
an M4, so no performance conclusions are drawn from that model). Rechecked at
`a488cc3d976e`, `76d68d306ed4` and `f6870935d3d7`: the scan cases and the 2,320 comparison pairs pass in every
configuration below.

Run `scripts/probe-apple-gpu.sh` with access to the Metal device. It fails if
Metal dispatch/completion evidence is absent, a result differs, or the default
compiler falls back from the flat path. The ordinary `scripts/probe.sh` remains
for CPU probes; the GPU source lives in `probes/apple_gpu/scan.vx`.

| Operation | Observed result |
|---|---|
| Byte access and plain little-endian INT32 decoding | Exact signed values, including MIN/MAX, across a 256-thread boundary and a partial final block. |
| Plain FLOAT decoding | Exact bits for signed zero, infinities, NaN payload, smallest positive subnormal, 20 and 21. |
| Comparison | Shared bit-based `> 20` and `> 0` predicates preserve IEEE results, including subnormals. Native subnormal `> 0` still fails (F6). |
| Row selection | Stable compaction preserves row IDs and both projected columns. Empty, one-row, full, partial and no-match batches pass. |
| Device batch consumption | A second GPU kernel reads compacted INT32 and FLOAT columns and the device row count before any explicit host transfer. Host checks its transformed results. |

All six cases pass with flat `-O0`, AST `-O0`, and flat `-O3`, each on actual Metal
and with `VX_METAL=0` (36 case runs). Each hardware run reports 18 Metal launches
and completion waits. A separate comparison probe checks all six predicates on
2,320 pairs per run (13,920 predicate results), using one additional Metal launch.
Changing only the consumer's integer division from 2 to 3
makes validation fail with `device consumer mismatch`.

This establishes operation feasibility. The fixture contains synthetic plain
value bytes, not a Parquet file. Compaction is deliberately serial on one lane;
parallel prefix sums, page boundaries, batch ownership, cancellation and memory
budgets still need implementation. GPU buffers are passed directly between
kernels on unified memory. The runtime can wait when an input's last use frees
it; this does not establish a fully asynchronous pipeline. Transfers to host are
only requested after all three kernels have been submitted. Device tensor sizes
remain limited to fewer than 2^31 elements by the current Metal backend.

## Original feature checks (Phase 0)

Historical results on Vx `df51035d`, on an Apple Silicon Mac, with the JIT
(`--run`). These describe the initial baseline; current status is recorded in the open and fixed entries.

| Feature the plan needs | Result | Probe |
|---|---|---|
| Start CPU threads, and share read-only data and a work queue between them | Works. A `tasks` block gives each `spawn` its own OS thread. Tasks borrow a `&Vec<u8>` and two `AtomicI64`s. The sum is the same with 1 and 4 tasks. 4 tasks are 4x faster (26 ms to 6 ms at `-O3`). | `probes/tasks_page_queue.vx` |
| `Result<T, ParseError>` where `ParseError` has an `Option` field (Vx#2901) | Correct output, but the flat code generator declines the whole program. See F1. | `probes/result_struct_error.vx` |
| `?` through three levels of calls with that `Result` | Works on both code generators. | `probes/result_struct_error.vx` |
| `Vec<u8>`, `Vec<i64>` in a tight loop | Works. `push` is as fast as in Rust. `get` and `set` are 4x to 6x slower than a raw pointer at `-O3` (F2). `Vec` lacks methods a decoder needs (F3). | `probes/vec_hot_loop.vx` |

## FIXED

### F1. Fixed: a `Result` whose error struct has an `Option` field left the flat code generator

- **Original revision:** `df51035d`
- **Verified fixed at `7fb49be57b0e`, still fixed at `f6870935d3d7`:** the reproducer reports `emitted module via
  the flat path` and prints `err 5 3`. The larger result/error probe also stays flat.
- **Reproducer:** `repros/result_error_with_option_field.vx`
- **Expected:** the program stays on the flat code generator.
- **Original behavior:** `declined main: an enum with no modelled instance layout`. The whole program
  then uses the AST code generator. The reader's error type has this shape, and almost
  every function returns it, so the whole reader would leave the flat path. With an enum
  field and plain integer fields, the program stays on the flat path.
- **Former workaround (no longer needed):** store the column and the page as `i32` with -1 for "not known", in place of
  `Option<i32>`. The error type can now use `Option<i32>` directly.
- **Issue:** [Vx#2901](https://github.com/vx-lang/Vx/issues/2901). Reproducer and use case added
  as a [comment](https://github.com/vx-lang/Vx/issues/2901#issuecomment-6812056461).
- **Fix:** [#3143](https://github.com/vx-lang/Vx/pull/3143) (`6cfc2ec2`) uses the
  completed worker layout when the registry layout of a struct payload is incomplete.

### F4. Fixed: `*r as T` cast before dereferencing

- **Original revision:** `df51035d`
- **Verified fixed at `7fb49be57b0e`, still fixed at `f6870935d3d7`:** the unchanged reproducer compiles and prints `7`.
- **Reproducer:** `repros/deref_then_cast.vx`
- **Expected:** `*v.get_ref(0) as i64` means `(*v.get_ref(0)) as i64`, as in Rust.
- **Original behavior:** two errors, `Unsupported cast: cannot cast from &u8 to i64` and
  `Cannot dereference non-pointer type`. Neither says that the problem is the order of the
  operators. A byte reader writes this expression often.
- **Former workaround (now optional):** write `(*r) as T`.
- **Issue:** [Vx#3270](https://github.com/vx-lang/Vx/issues/3270)
- **Fix:** [#3294](https://github.com/vx-lang/Vx/pull/3294) (`0b2d4c2b`) makes unary
  operators bind tighter than `as`, matching Rust.

### F11. Fixed: `assert(false, ..)` failed the compile, also on a branch that may never run

- **Original revision:** `a488cc3d976e`; unchanged through `76d68d306ed4`.
- **Verified fixed at `f6870935d3d7`:** the unchanged reproducer compiles and prints `ok`
  on both code generators. A false `assert` in a function `check(n)` under `if n < 0`,
  and one under `if n > 100000000`, also compile and print `ok`.
- **Reproducer:** `repros/assert_false_in_branch.vx` puts `assert(false, ..)` under
  `if getpid() < 0`. Run it with `scripts/vxc --run`.
- **Original behavior:** E8002 "Comptime assert failed". The checker evaluated each
  `assert` condition on its own and reported a false one without looking at the branch
  around it, also in a `match` arm and in a function that nothing calls.
  [Vx#526](https://github.com/vx-lang/Vx/issues/526) had called this right for `assert`
  and made `panic(msg)` the way to fail at run time.
- **Fix:** [#4030](https://github.com/vx-lang/Vx/pull/4030) (`e85f66eb`, issue
  [Vx#4003](https://github.com/vx-lang/Vx/issues/4003)). Inside a branch of an `if` whose
  condition the checker does not know, or an arm of a `match` with more than one arm, a
  false `assert` stays in the program as a run-time check. A false `assert` in the body of
  a function, in a branch whose condition the checker knows to be true, or in the only arm
  of a `match` is still E8002.
- **Former workaround (now optional):** `panic("..")` in a branch that must fail at run
  time.
- **Related:** [Vx#3118](https://github.com/vx-lang/Vx/issues/3118) is a different E8002
  bug, where the `assert` is true at run time but the checker uses the value a variable
  had before a loop. Not rechecked here.
