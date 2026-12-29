# Friction log

Each entry is one thing in Vx that made the reader harder to write, slower, or less safe.
Each entry records the original reproduction and the status at the pinned revision.
Open items come first; resolved entries are archived under [FIXED](#fixed).
[Investigations](#investigations) holds open questions about entries that are fixed or settled
but not understood: what is left after the fix, and how Vx compares with Rust or Zig there.
Historical measurements retain their original revision; they are not current benchmarks.
Each open entry has a GitHub issue with the label `friction`, a sub-issue of
[#109](https://github.com/minzyfox/vinyl/issues/109); the issue closes when the entry moves to
FIXED and Vinyl drops its workaround. A new entry gets its issue in the same PR.

Run a probe or a reproducer with the pinned compiler:

```sh
$VX_SNAPSHOT/build.sh                    # once, and after vx-revision.txt changes (see the README)
scripts/probe.sh                         # every probe in probes/, on both code generators
VX_FLAT_DBG=1 scripts/vxc --run repros/<file>.vx
```

## Open items

Rechecked at Vx `a38be4acc5c6` (2026-12-28, 260 commits after `2812101afda5`). F24 and F26
are fixed in Vx, and Vinyl dropped their workarounds. F21 is fixed in Vx but Vinyl does not use
it yet, so the entry stays open (see its entry). The other reproducers report what their entries
say, and their linked Vx issues are still open. F23 was not measured again. Vx now tells a
read-only pointer from a mutable one: `Vec::as_mut_ptr` takes `&mut self` and `as_ptr` gives
`*const T` (Vx PR [#5716](https://github.com/vx-lang/Vx/pull/5716)), so Vinyl takes `as_ptr()`
where it only reads. F24 and F26 were fixed at `a38be4acc5c6`, F22 at
`a41e74d89a85`, F18 at `92adf25c94fe`, F20 at `311a9f4d3459`, F16 at `ea0d9e8ca321`, F9 and F10
at `06d0dc17338b`, F13 at `c764af261852`, F5 at `d0d9d25d5c98`, F15 at `8b955de6e2e5`, and F2
and F12 at `c1c1398dd8ad`.

| Entry | Status at the pinned revision |
|---|---|
| F3: `Vec` sizes and buffer methods | Partly addressed: `zeroed`, `extend_from_raw`, `reserve`, `set_len`, `truncate` and `clear` exist. `swap` and `wipe` are new. Lengths are still `i32`; `resize` and `extend_from_slice` are absent. [Vx#3271](https://github.com/vx-lang/Vx/issues/3271). Tracked in [#117](https://github.com/minzyfox/vinyl/issues/117). |
| F6: Metal subnormal FLOAT comparisons | Native comparisons flush subnormal inputs on Metal; all six bit-based IEEE predicates are implemented and verified. Tracked in [#118](https://github.com/minzyfox/vinyl/issues/118). |
| F7: File errors | Mostly addressed: `File::open`, `read`, `write` and `seek_to` return `Result<_, FileError>`. Most failure categories still become `Os(code)`, and `read` always fills from the start of its buffer. `FileError` gained `InvalidInput`, so a full `match` needs a new arm. [Vx#1341](https://github.com/vx-lang/Vx/issues/1341) is closed; no open issue tracks these two gaps. Tracked in [#119](https://github.com/minzyfox/vinyl/issues/119). |
| F8: Bounded byte slices | Partly addressed: `core::slice::Slice<T>` and `Vec::slice` give a checked, borrowing view with an `i32` length; tasks may share one, and `Slice<u8>::find_byte` exists. `SliceMut<T>` and `Vec::slice_mut` give a writable one. `&[u8]` still does not parse. A struct cannot keep a `Slice` into bytes that its own owner holds, so `ByteReader` stays. [Vx#534](https://github.com/vx-lang/Vx/issues/534). Tracked in [#120](https://github.com/minzyfox/vinyl/issues/120). |
| F14: Private constants | Partly addressed: a `const` with no level is private to its file, and `pub const` and `pkg const` parse. Two files still cannot each have a private constant of one name (E6012), though two private structs of one name are fine. [Vx#5404](https://github.com/vx-lang/Vx/issues/5404). Tracked in [#121](https://github.com/minzyfox/vinyl/issues/121). |
| F17: A struct generic over memory | `struct Column<M : Memory> { values : Tensor<i32, [?], Memory::M> }` is E6025, though a function can take that tensor. Arrow holders exist once per memory kind (docs/ENGINES.md, R6). [Vx#4264](https://github.com/vx-lang/Vx/issues/4264). Tracked in [#122](https://github.com/minzyfox/vinyl/issues/122). |
| F19: A kernel write at an index read from a tensor | A write in a loop of blocks at an index read from a tensor is E6032, even when the host made the indices disjoint. So no threadgroup per page and no scatter: each lane writes at `g * n + l` and finds its work by a search (ENGINES.md, R9). [Vx#3450](https://github.com/vx-lang/Vx/issues/3450). Tracked in [#123](https://github.com/minzyfox/vinyl/issues/123). |
| F21: Contracts: struct invariants and a search loop | Fixed in Vx at the pinned revision: a struct's value `invariant` is enforced (E8019 at a literal, a `return` or a call; Vx PR [#5337](https://github.com/vx-lang/Vx/pull/5337)), and the bounds invariant of the binary search is proven with the Vx solver and with z3, also with the real midpoint. Vinyl has no contract on `page_of` yet: its callers, eight kernels, cannot show `pages >= 1`, and without that the invariant is not proven (see the entry). Tracked in [#124](https://github.com/minzyfox/vinyl/issues/124). |
| F23: A `pub` function of an executable keeps external linkage | Every function but `main` is `hidden`, so LLVM does not inline a large one with several callers, and keeps a copy of each one it inlined everywhere. At `06d0dc17338b`, `f32_bits_matches` in the CPU filter's loop cost 1.6 times what it costs with internal linkage, which matched Rust. At `ea0d9e8ca321` and `311a9f4d3459` internal linkage no longer inlines it, and is the slower of the two (399 ms against 303 at `311a9f4d3459`); not traced. At `a41e74d89a85` internal linkage is faster again: 213 ms against 302, and 47 against 131 for the `flat` way. The CPU driver no longer calls it there. [Vx#4571](https://github.com/vx-lang/Vx/issues/4571). Tracked in [#126](https://github.com/minzyfox/vinyl/issues/126). |
| F25: A reference to a field of a `Vec` element | `&v.get_ref(i).a` cannot be returned (E4005, "points into this function's stack frame"), though `v.get_ref(i)` can. Worked around in `WorkList` (src/file/work.vx), which keeps each chunk's decompressed bytes in a vector of its own. [Vx#5405](https://github.com/vx-lang/Vx/issues/5405). Tracked in [#140](https://github.com/minzyfox/vinyl/issues/140). |
| F27: A store through a `&mut` after a field moved out of a local struct leaves the flat path | After `t.symbols = copy.symbols` moves a field out of a local, the next store through `t` makes the flat code generator decline the function, and the program goes to the AST code generator. Worked around in `read_seq_table` (src/codec/zstd.vx), which replaces the whole table. [Vx#4913](https://github.com/vx-lang/Vx/issues/4913). Tracked in [#143](https://github.com/minzyfox/vinyl/issues/143). |

### F3. Partly addressed: `Vec` uses `i32` for lengths and indices

- **Original revision:** `df51035d`
- **Rechecked at `d0d9d25d5c98`:** unchanged; no commit touches `std/vec.vx`. [Vx#3271](https://github.com/vx-lang/Vx/issues/3271) is open.
- **Rechecked at `76d91b803741`:** Vx PRs [#4351](https://github.com/vx-lang/Vx/issues/4351) and [#4355](https://github.com/vx-lang/Vx/issues/4355) add four of the methods that [Vx#3271](https://github.com/vx-lang/Vx/issues/3271)
  asks for: `reserve(extra : i32)`, `unsafe set_len(len : i32)`, `truncate`, `clear`, and also
  `capacity()`. `reserve` panics when the new length would not fit in an `i32`. `resize` and
  `extend_from_slice` are still absent, and lengths are still `i32`. `exec::cpu` now reserves the
  output filter column once per row group.
- **Rechecked at `8b955de6e2e5`:** unchanged; no commit touches `std/vec.vx`.
- **Rechecked at `b7c41ef05dfb`:** unchanged. `Vec::slice` (F8) and the new `Slice<T>` also use
  `i32` lengths.
- **Rechecked at `c1c1398dd8ad`:** source inspection; `std/vec.vx` adds no sizing methods
  and no wider lengths since `a488cc3d976e`. Since `f6870935d3d7` it adds `IndexMut`
  (`v[i].n = x`, [Vx PR #4170](https://github.com/vx-lang/Vx/issues/4170)), `PartialEq`/`Eq`/`Hash` for `Vec<T>`, and the out-of-line
  index failure that fixed F2; `len()` still returns `i32`. Two methods added before that cover sizing
  and filling an output once:
  - `unsafe fn zeroed(len : i32) -> Vec<T>` makes `len` zeroed elements with one
    allocation and one fill.
  - `unsafe fn extend_from_raw(&mut self, src : *const T, count : i32)` appends
    `count` values with one copy and grows at most once.

  Lengths, capacities and indices are still `i32`. `reserve`, `set_len`, `resize`
  and a bounded `extend_from_slice` (which needs F8) are still absent. The safe
  `File::read` (F7) reads into a `Vec<u8>`, so one call reads less than 2^31 bytes.
- **Rechecked at `375390d4b6d8`:** `push` now grows a `Vec` past 2^30 elements, up to the
  largest `i32` capacity ([Vx PR #4948](https://github.com/vx-lang/Vx/issues/4948)), and LLVM inlines
  `push` into a loop again ([PR #5015](https://github.com/vx-lang/Vx/issues/5015)). Lengths are still
  `i32`; `resize` and `extend_from_slice` are still absent.
- **Rechecked at `a38be4acc5c6`:** `Vec::swap` ([Vx PR #5629](https://github.com/vx-lang/Vx/pull/5629))
  and `Vec::wipe` ([PR #6024](https://github.com/vx-lang/Vx/pull/6024)) are new, and `as_ptr` gives
  `*const T` ([PR #5716](https://github.com/vx-lang/Vx/pull/5716)). `len() -> i32` is unchanged;
  `resize` and `extend_from_slice` are still absent.
- **Reproducer:** `stdlib/std/vec.vx` in Vx: `with_capacity(capacity : i32)`,
  `len() -> i32`, `get(index : i32)`.
- **Expected:** lengths of 2^31 and more. A Parquet column of a large file can have more
  than 2^31 bytes (for example the data buffer of a string column).
- **Actual:** a `Vec` cannot hold 2^31 elements or more. There is also no `reserve`,
  `resize`, `set_len` or `extend_from_slice`, which a decoder uses to size an output once and
  fill it with a copy.
- **Workaround:** allocate large buffers with `malloc` through FFI, in an owning type with
  `Drop`. Check every size against 2^31 until then. Below 2^31, use `Vec::zeroed` for
  a decode output, `extend_from_raw` for bulk copies and `reserve` before a `push` loop of
  known length.
- **Issue:** [Vx#3271](https://github.com/vx-lang/Vx/issues/3271), open.
- **Suggested change:** `i64` lengths and indices, `resize` and `extend_from_slice`.

### F6. Native Metal FLOAT comparisons flush subnormal inputs

- **Revision / hardware:** `76d68d306ed4`, Apple M4 Pro, actual Metal dispatch;
  rechecked unchanged at `c1c1398dd8ad`, `b7c41ef05dfb`, `8b955de6e2e5`, `76d91b803741` and
  `d0d9d25d5c98` (still prints `positive subnormal > 0: 0` on actual Metal).
- **Reproducer:** `repros/apple_gpu_subnormal_compare.vx`:

  ```sh
  VX_DISPATCH_VERBOSE=1 scripts/vxc --host default \
    --machine "$(scripts/vx-dir.sh)/fleet/m4-uma.vx" --run repros/apple_gpu_subnormal_compare.vx
  ```

- **Expected:** the smallest positive IEEE f32 (`from_bits(1)`) is greater than zero;
  print `positive subnormal > 0: 1`.
- **Actual:** prints `positive subnormal > 0: 0`. Plain decoding preserves the bits,
  but native comparison does not preserve this predicate's result. The backend's
  CPU copy also enables flush-to-zero; agreement with it alone cannot validate
  Parquet semantics. This is documented in Vx's
  [GPU backend contract](https://github.com/vx-lang/Vx/blob/7fb49be57b0ed8a7bb1f2302fabea8d0d8cd708c/docs/gpu_backends.md).
- **Workaround implemented:** `src/values/float_compare.vx` provides `f32_bits_eq`,
  `f32_bits_ne`, `f32_bits_lt`, `f32_bits_le`, `f32_bits_gt` and `f32_bits_ge`.
  Both operands are encoded `u32` words, so an arbitrary binary32 filter constant
  never passes through a floating-point operation. NaNs are unordered (`!=` is
  true and the other five predicates are false); signed zeros compare equal.
  Integer sign/magnitude ordering handles normal and subnormal values and infinities.
  Functions are pure and callable on `Topology::Any` (CPU and device).
- **Cost on the CPU, and the form the drivers run:** chosen by the operator at each value, these
  branchy predicates made the CPU filter 6 times slower than the hardware `<` (365 against 61
  ms over 128,000,000 values, `probes/filter_select.vx`, Apple M2 Pro), partly because the
  loop called `f32_bits_matches` instead of inlining it (F23). The CPU driver now compares
  integer keys against a range prepared once per scan (`f32_bits_range` and `key_in` in
  src/values/compare.vx; DECODE.md, step 2): 93 ms, still with no floating-point operation, so the
  workaround holds on Metal. The predicates here remain the definition the ranges are tested
  against.
- **Usage:** compile with `--package vinyl=src`, import `vinyl::values::float_compare`, and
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

### F7. Mostly addressed: `File` has fallible open, read, write and seek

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
- **Rechecked at `c1c1398dd8ad`:** the probes pass unchanged. `seek` takes
  `&mut File` in place of `*mut File` since [Vx PR #3894](https://github.com/vx-lang/Vx/issues/3894), so it needs no raw pointer; its
  result is unchanged. `file_error` is unchanged. New since `f6870935d3d7`: `remove_file`,
  `file_kind` and `PendingFile` ([Vx PR #4156](https://github.com/vx-lang/Vx/issues/4156)), which also return `FileError`.
- **Rechecked at `b7c41ef05dfb`:** [Vx PR #4251](https://github.com/vx-lang/Vx/issues/4251) adds `modified_time`, `set_modified_time`,
  `create_folder` and the variant `FileError::AlreadyExists`. A `match` that named every
  variant no longer compiles (E3020). `open_error` in `src/file/input.vx` and the probe now name it.
  `seek` and `read` are unchanged.
- **Rechecked at `8b955de6e2e5`:** unchanged; no commit touches `std/fs.vx`.
- **Rechecked at `76d91b803741`:** [Vx PR #3613](https://github.com/vx-lang/Vx/pull/3613) is
  merged. It adds `File::seek_to(SeekFrom) -> Result<u64, FileError>` (`Start(u64)`,
  `Current(i64)`, `End(i64)`), `stream_position`, `OpenOptions` and the variant
  `FileError::InvalidInput` (bridge status 4: options that do not go together, or a seek before
  the start). The raw `seek` and its -1 remain. The fallible bridge calls (`vx_file_try_read`,
  `_write`, `_seek`, `_open_options`) are now private to `std::fs`, so `probes/file_input/io.vx`
  no longer calls `vx_file_try_read`. `src/file/input.vx` and `probes/file_input/safe_api.vx` use
  `seek_to` and name `InvalidInput`; the probe checks that a seek before the start gives it.
- **Rechecked at `d0d9d25d5c98`:** the probes pass unchanged; no commit touches `std/fs.vx`.
  [Vx#1341](https://github.com/vx-lang/Vx/issues/1341) was closed as complete on 2026-11-30, after [PR #3613](https://github.com/vx-lang/Vx/issues/3613); its closing comment records
  `Os(code)` for the other failures as the shipped design. The two gaps under **Still missing** remain.
- **Still missing:**
  - `FileError` drops most of the bridge's categories. Only bridge statuses 1
    (`NotFound`), 2 (`PermissionDenied`), 3 (`AlreadyExists`), 4 (`InvalidInput`) and 13
    (`NotInFolder`) have their own variant. Every other status, including -1 and the
    categories 5 to 12, becomes `Os(native_code)`. `has_native_code` is ignored, so
    `Os(0)` does not say which failure it was. See `file_error` in
    [`stdlib/std/fs.vx`](https://github.com/vx-lang/Vx/blob/c1c1398dd8adb292bbc0d84423970badca478460/stdlib/std/fs.vx).
  - `read` always writes from the start of the `Vec`, so a loop that fills a buffer
    in parts needs a second buffer and a copy. There is no `read_exact`. One call reads
    less than 2^31 bytes (F3).
  - ~~`String` has no safe constructor from a literal.~~ Fixed at `c1c1398dd8ad`: a string
    literal is its bytes and a NUL, so `String::from_bytes("abc", 3).unwrap()` needs no
    `unsafe` ([Vx PR #4137](https://github.com/vx-lang/Vx/issues/4137); checked on both code generators). `String::from_utf8(&v)` and
    `String::from_bytes(p, n)` ([Vx PR #4103](https://github.com/vx-lang/Vx/issues/4103), since `f6870935d3d7`) cover a path read from
    data.
- **Workaround:** use the safe API for opening and reading. Treat `Os(code)` as an
  unclassified failure and keep the code for the message. Read into a scratch `Vec` and
  copy into the output until reads at an offset are available. Seek with `seek_to`.
- **Issue:** [Vx#1341](https://github.com/vx-lang/Vx/issues/1341), closed as complete on
  2026-11-30. It asked for structured errors from open, read and write. No open issue covers
  the two gaps above.

### F8. Partly addressed: `Slice<T>` is a checked view of part of a `Vec`; `&[u8]` does not parse

- **Original revision:** `a488cc3d976e`. There Vx had no slice type. `Vec::as_slice()` returned
  `&T`, a pointer to the first element without a length.
- **New at `b7c41ef05dfb`:** [Vx PR #4262](https://github.com/vx-lang/Vx/pull/4262) adds
  `core::slice::Slice<T>`, a pointer and an `i32` length. A `PhantomData<&T>` field makes it
  borrow its owner, so the owner cannot change while the slice is in use. `v.slice(from, to)`
  checks the range once, `s[i]` checks the index against the slice, and `==` and `Hash` read
  the values with no check. `Slice::from_raw_parts(ptr, len)` is `unsafe`. Its only other
  methods are `len`, `is_empty` and `slice`: no `as_ptr`, no copy out, no iterator. `File::read`
  still takes a `&mut Vec<u8>`, and `Mapping` has no `as_slice`.
- **Rechecked at `8b955de6e2e5`:** unchanged.
- **Rechecked at `76d91b803741`:** `Slice<T>` is `Send` and `Sync` when `T` is `Sync`, so tasks
  can share one ([Vx PR #4346](https://github.com/vx-lang/Vx/issues/4346)). `Slice<u8>::find_byte` searches as `memchr` does ([PR #4352](https://github.com/vx-lang/Vx/issues/4352)), and
  `Vec` and `Slice` read SIMD lanes ([PR #4379](https://github.com/vx-lang/Vx/issues/4379)). `&[u8]` still does not parse, and the reason
  Vinyl keeps `ByteReader` is unchanged.
- **Rechecked at `d0d9d25d5c98`:** unchanged; `&[u8]` still does not parse, and no commit
  touches `core/slice.vx`.
- **Rechecked at `a38be4acc5c6`:** `SliceMut<T>` and `Vec::slice_mut` give a checked view that
  writes to part of a `Vec` ([Vx PR #5656](https://github.com/vx-lang/Vx/pull/5656)), with an `i32`
  length like `Slice<T>`. `&[u8]` still does not parse, and the reason Vinyl keeps `ByteReader` is
  unchanged.
- **Reproducer:** `repros/byte_slice_parameter.vx`. `&[u8]` still fails parsing with
  `Expected type identifier`, on both code generators and with `-O3`.
- **Why Vinyl keeps `ByteReader`:** a `Slice` borrows its owner. `Scan` owns the footer
  bytes, and the decoded `FileMetaData` beside it keeps readers into them. A struct cannot hold
  a borrow of its own field, in Rust as well, so these readers cannot be `Slice`s. A `Slice` is
  also limited to 2^31 values (F3). `ByteReader` stays a pointer, a `u64` length and a position.
  The owner of the bytes must outlive every reader, and the compiler does not check this.
- **Workaround (applied in `src/file/bytes.vx`):** `byte_reader(ptr, len, base)` is `unsafe`, and
  `unsafe fn vec_reader(&Vec<u8>, base)` takes the length from the `Vec`. Every read checks the
  remaining length. Ranges are checked with subtraction after the offset is checked, so
  `offset + length` never overflows. `same_bytes` compares two readers with
  `core::ptr::compare_bytes`.
- **Issue:** [Vx#534](https://github.com/vx-lang/Vx/issues/534), open: [PR #4262](https://github.com/vx-lang/Vx/issues/4262) cites it
  without closing it. [PR #1709](https://github.com/vx-lang/Vx/pull/1709) (fat slice references)
  is still a draft.

### F14. Partly addressed: two files cannot each have a private `const` of one name

- **Revision:** `c1c1398dd8ad`, found while writing `src/file/metadata.vx`; rechecked unchanged at
  `b7c41ef05dfb`, `8b955de6e2e5`, `76d91b803741`, `d0d9d25d5c98` and `06d0dc17338b` (E6012 on both
  code generators).
- **Reproducer:** `repros/const_name_clash.vx` with `repros/const_name_clash/a.vx` and `b.vx`:

  ```sh
  scripts/vxc --package p=repros/const_name_clash --run repros/const_name_clash.vx
  ```

- **Expected:** each file's `const LIMIT` is its own, as a function with no `pub` is private to
  its file ([Vx PR #3901](https://github.com/vx-lang/Vx/issues/3901)): two files may each have a private `fn helper`, and the program
  prints `28 7`.
- **Actual:** E6012, "const 'LIMIT' is declared in more than one input", on both code
  generators. `pub const` does not parse ("Expected 'fn' after 'pub', 'pkg' or 'extern'"). So
  every `const` is visible in every file of the program, and no two files may use one name.
  The corpus walker's own `FOOTER_SIGNATURE` clashed with the one in `src/file/metadata.vx`.
- **Rechecked at `a41e74d89a85`:** partly addressed by Vx PR
  [#5349](https://github.com/vx-lang/Vx/pull/5349) (step 7 of Vx's `docs/lang/visibility.md`).
  A struct, an enum, a trait and a constant with no level are now private to their file, and
  `pub const` and `pkg const` parse. The reproducer is still E6012, now with E5005 on a file's
  use of its own `LIMIT` ("`LIMIT` is private to `b.vx`"): the name resolves to the other file's
  constant. Two files that each declare a private `struct Box` build and print `28 7`, so only
  constants clash. Vinyl now marks `pub` each struct, enum, trait and constant that another file
  names, and leaves the rest private.
- **Workaround:** give each constant a name that no other file uses, and declare it in one
  place. Since `a41e74d89a85` a constant that another file reads is `pub const`, as
  `TYPE_INT32` and the other enum constants of `src/file/metadata.vx` are.
- **Issue:** [Vx#5404](https://github.com/vx-lang/Vx/issues/5404), filed 2026-12-16: "Two files
  cannot each declare a private constant of one name (E6012)". A likely cause: `declared_names`
  in Vx's `src/name_clashes.rs`, which renames a clashing struct, enum, trait or function, does
  not collect constants, so a clashing constant reaches the E6012 check. Searches of the Vx issues
  and PRs before it was filed (the E6012 message, E6012, private constants or structs of one name
  in two files) found none. [Vx#489](https://github.com/vx-lang/Vx/issues/489), on item
  visibility, was closed on 2026-12-03 as done for functions.
- **Suggested change:** let each file's private `const` be its own, as for a private function
  or struct.

### F17. A struct cannot be generic over the memory of a tensor field

- **Revision:** `b7c41ef05dfb`, found while designing the engine layers ([ENGINES.md](ENGINES.md));
  rechecked unchanged at `8b955de6e2e5`, `76d91b803741` and `d0d9d25d5c98` (the same three errors).
- **Reproducer:** `repros/struct_generic_over_memory.vx`:

  ```sh
  scripts/vxc --run repros/struct_generic_over_memory.vx
  ```

- **Expected:** prints `7`. A function may take `&Tensor<i32, [?], Memory::M>` for any memory
  `M` (`std::bulk_hash` and `std::nn` do), so a struct may hold one, and a `Column<CPU_DRAM>` and
  a `Column<HBM>` share their code.
- **Actual:** E6025 on both code generators: "`Memory::M` in field 'values' of struct 'Column'
  names no location: no declared topology holds `Memory::M`". The struct initialization then
  reports `Tensor<i32, [?], Memory::M>` against `Tensor<i32, [?]>`.
- **Workaround:** write the layout once as functions generic over `M`, and declare one thin
  holder struct for each memory kind: host arrays in `arrow`, device arrays in the GPU driver.
- **Issue:** [Vx#4264](https://github.com/vx-lang/Vx/issues/4264), open.
  [Vx#429](https://github.com/vx-lang/Vx/issues/429) and
  [Vx#424](https://github.com/vx-lang/Vx/issues/424) put placement in the tensor type; neither
  covers a struct's memory parameter.

### F19. A kernel cannot write at an index read from a tensor

- **Revision / hardware:** `76d91b803741`, Apple M4 Pro with `fleet/m4-uma.vx`, found while
  checking cuDF's page-per-block decode ([references/cudf.md](references/cudf.md)) for the GPU
  driver; rechecked unchanged at `d0d9d25d5c98` (E6032 on both code generators).
- **Reproducer:** `repros/across_blocks_indexed_write.vx`:

  ```sh
  scripts/vxc --host default --machine "$(scripts/vx-dir.sh)/fleet/m4-uma.vx" \
    --run repros/across_blocks_indexed_write.vx
  ```

- **Expected:** prints `0 1 2 3 4 5 6 7`. Block `g` writes slots `first[g]` and `first[g] + 1`,
  and the host made `first` so that no two blocks share a slot.
- **Actual:** E6032, "two passes of this block loop may write the same element of `out`: an
  index of the write must fix `g`", with and without `VX_METAL=0`. The race check cannot use
  facts about a tensor's contents. A write at `g * n + l` passes, because the index itself fixes
  the block.
- **Why it matters:** two GPU layouts depend on such writes. cuDF decodes one page per thread
  block, writing from the page's first row, and a stream compaction writes each selected row at
  its prefix sum (`sel[pos[i]] = i`). Both are refused.
- **Workaround:** one lane for each output index, which it reads its input for. For decode, the
  lane of row `r` finds its page by a binary search over the pages' first values
  (`probes/engines/row_per_lane.vx`, which agrees with the CPU on Metal and with `VX_METAL=0`).
  For compaction, each selected-row slot searches the prefix sums for its row. Each costs a
  search of `log2(pages)` or `log2(rows)` reads for each lane. ENGINES.md R9 makes it a rule.
  Atomic counters (`atomic_fetch_add_u32` slots) pass the check but lose row order, and an
  `mlir!` block with a trusted `writes_only` clause cannot run under `VX_METAL=0` when it uses
  `threads:`.
- **Issue:** [Vx#3450](https://github.com/vx-lang/Vx/issues/3450), open: "a block loop cannot
  write at a row that it reads from a tensor, so a kernel cannot scatter".
  [Vx#3562](https://github.com/vx-lang/Vx/issues/3562), open, proposes `Distinct<..>`, a tensor
  whose elements are all different, which would let the proof accept such writes.
- **Suggested change:** `Distinct<..>` or a checked "these ranges do not overlap" fact that the
  host establishes before the launch, such as increasing first values with lengths that fit.

### F21. Contracts: a struct's value invariant is not enforced, and a search loop is not proven

- **Revision:** `76d91b803741`, found while deciding where Vinyl uses contracts (ENGINES.md, R10);
  rechecked unchanged at `d0d9d25d5c98`: (a) prints `19`, (b) is E8009. Rechecked at
  `06d0dc17338b`, where the solver written in Vx answers the prover's queries by default (Vx PR
  [#4557](https://github.com/vx-lang/Vx/issues/4557)) and `VX_SOLVER=z3` chooses z3: unchanged with both.
  `requires` is checked at every call (E8006), `ensures` and loop invariants are proven over
  linear integer arithmetic with overflow in mind, and a proven contract leaves the optimized IR
  unchanged. Two gaps remain.
- **(a) Reproducer:** `repros/struct_value_invariant.vx`. `struct Reader { len, pos, invariant
  pos <= len }` is accepted; the literal `Reader { len: 4, pos: 9 }` and a method that moves
  `pos` past `len` both compile, and the program prints `19`. Only `invariant true`, which keeps
  construction in the type's file, has an effect. Still `19` at `a41e74d89a85`. **Issue:** [Vx#3818](https://github.com/vx-lang/Vx/issues/3818),
  "type invariants: the file of a type proves its invariant (step 2)", closed on 2026-12-16 by
  Vx PR [#5337](https://github.com/vx-lang/Vx/pull/5337) (`33901c894ab1`), which is after the
  pinned revision. Recheck at the next pin.
- **(b) Reproducer:** `repros/search_loop_invariant.vx`. A loop that moves `lo` up to `mid` or
  `hi` down to `mid - 1`, with `mid = lo + 1` and `lo < hi` in the body, is E8009 for the
  invariant `lo >= 0 && lo <= hi && hi < pages`, which holds. With the real midpoint
  `lo + (hi - lo + 1) / 2` it is E8009 as well, also with a guard that bounds the half. A counting
  loop with `invariant(i >= 0 && i <= n)` is proven. The cause has not been traced. **Issue:**
  none found.
- **Also:** contracts on `place_i32` and `place_u32` (src/exec/cpu.vx) were tried and dropped:
  the loop invariants are accepted, but the `ensures` needs `Vec::len() >= 0`, which the prover
  does not know, every caller must then prove `at <= len`, and the prover does not relate `len`
  to the tensor's length, so the unchecked writes would not be proven in bounds anyway.
- **Workaround:** no contract where it cannot be proven; the GPU's `page_of` is tested directly
  (`tests/gpu/page_of.vx`) instead.
- **Rechecked at `2812101afda5`:** fixed in Vx. (a) is now three E8019 errors: "the compiler
  cannot prove the invariant `pos <= len` of `Reader`" at the literal, at the `return` of `skip`
  and before the call to `skip`. (b) prints `4` with the Vx solver and with `VX_SOLVER=z3`, and so
  does the real midpoint `lo + (hi - lo + 1) / 2`; a false invariant (`hi < pages - 5`) is still
  E8008, so the loop is checked. In `page_of` (src/exec/gpu.vx) the contract `requires pages >= 1`,
  `ensures return >= 0 && return < pages` with that invariant is proven, but each of the eight
  kernels that call it gets E8006: none of them knows `pages >= 1`. Without the `requires`, the
  invariant `lo >= 0 && (pages < 1 || (lo <= hi && hi < pages))` is E8009, because nothing bounds
  `hi - lo + 1` when `pages < 1`. The entry closes when Vinyl carries `pages >= 1` from the work
  list to the kernels and gives `page_of` its contract.

### F23. A `pub` function of an executable keeps external linkage, which blocks inlining

- **Revision / hardware:** `c764af261852`, Apple M2 Pro, found while tracing the CPU filter
  (BENCHMARKS.md).
- **Rechecked at `06d0dc17338b`:** unchanged. Every function but `main` and the `extern` ones is
  still `define hidden`; the `bits` way, `lt`, `c = 1`, takes 372 ms `hidden` and 246 ms
  `internal` (medians of 5).
- **Rechecked at `ea0d9e8ca321`:** still `define hidden` (199 functions), but the comparison has
  turned around. Medians of 5, by the commands below:

  | `bits` way | `hidden` | `internal` |
  |---|---|---|
  | `lt`, `c = 1` | 259 ms (was 372) | 418 ms (was 246) |
  | `eq`, `c = 1` | 196 ms | 208 ms |

  After `-O3`, neither build inlines `f32_bits_matches` into the loop, and its body is the same
  186 lines in both. With `hidden`, `sel_bits` calls it once per value, as before. With
  `internal`, `sel_bits` is inlined into `main` and the call stays in the loop. Why `hidden`
  got faster and `internal` stopped inlining is not traced. The range form is unchanged at
  92 ms. So internal linkage alone no longer shows the gain this entry measured; the entry
  stays open while the call per value does.
- **Rechecked at `311a9f4d3459`:** still `define hidden` (199 functions). Medians of 5, by the
  commands below:

  | `bits` way | `hidden` | `internal` |
  |---|---|---|
  | `lt`, `c = 1` | 303 ms (was 259) | 399 ms (was 418) |
  | `eq`, `c = 1` | 176 ms (was 196) | 196 ms (was 208) |

  `f32_bits_matches` is still not inlined into the loop in either build, and its body is still
  186 lines. With `internal`, `sel_bits` now stays a function of its own rather than being
  inlined into `main`. The range form takes 84 ms (was 92) in both builds.
- **Rechecked at `92adf25c94fe`:** unchanged: still `define hidden` (199 functions), and
  `f32_bits_matches` is still a call in the loop of both builds, its body 186 lines. Medians of 5:
  `lt` 303 ms `hidden`, 403 `internal`; `eq` 179 and 197; the range form 85 in both.
- **Rechecked at `375390d4b6d8`:** unchanged: still `define hidden` (203 functions), and
  `f32_bits_matches` is still a call in the loop of both builds, its body 184 lines. Medians of 5:
  `lt` 300 ms `hidden`, 397 `internal`; `eq` 176 and 195; the range form 81 in both.
- **Rechecked at `a41e74d89a85`:** still `define hidden` (204 functions), and `f32_bits_matches`
  is still a call in the loop of both builds, its body 186 lines. With `internal`, `sel_bits` and
  `check_edges` are inlined into `main` again. The comparison has turned back: medians of 5, `lt`
  302 ms `hidden` and 213 `internal`, `eq` 175 and 136. The `flat` way, which calls no element
  function, takes 131 ms `hidden` and 47 `internal`. The range form takes 81 ms in both. Not traced.
- **Reproducer:** `probes/filter_select.vx`, the `bits` way: `f32_bits_matches(v, op, c)` in a
  loop over 128,000,000 values, with `op` from the command line. To see the call and the effect
  of the linkage (LLVM tools on `PATH`):

  ```sh
  scripts/vxc -O3 --package vinyl=src --emit-llvm probes/filter_select.vx > /tmp/p.mlir
  mlir-translate --mlir-to-llvmir /tmp/p.mlir > /tmp/p.ll
  sed -E 's/^define hidden /define internal /' /tmp/p.ll > /tmp/p-int.ll
  for f in p p-int; do
    opt '-passes=default<O3>' -mtriple=arm64-apple-macosx -mcpu=apple-m1 -S /tmp/$f.ll -o /tmp/$f-opt.ll
    clang -O3 -mcpu=apple-m1 /tmp/$f-opt.ll "$(scripts/vx-dir.sh)/target/release/libvx_std_core.a" -o /tmp/$f
  done
  /tmp/p lt; /tmp/p-int lt
  ```

- **Expected:** a whole program is one module, so LLVM may treat a function that only the
  program calls as its own, as rustc's crate-local functions are: inline it where that pays,
  and drop its body when no call is left.
- **Actual:** every function but `main` and the `extern` ones is `define hidden` (abi.md,
  section 4). After `-O3`, `f32_bits_matches` holds its six predicates and `f32_bits_cmp` six
  times inlined, 155 lines, and the loop calls it once per value; `f32_bits_lt` and the others
  are still defined, though nothing calls them. With only the linkage changed to `internal`,
  the loop has no call and the unused bodies are gone. Medians of 5, same IR otherwise:

  | `bits` way | `hidden` | `internal` | Rust 1.94, `-C opt-level=3` |
  |---|---|---|---|
  | `lt`, `c = 1` | 393 ms | 242 ms | 240 ms |
  | `eq`, `c = 1` | 338 ms | 222 ms | 137 ms |

  The range form, small enough to inline either way, takes 93 ms in all three. `eq` stays
  slower than in Rust with internal linkage; that gap was not traced.
- **Workaround:** the CPU driver no longer calls `f32_bits_matches` in a loop: it calls
  `key_in`, a few instructions (DECODE.md, step 2). Keep any element function that a hot loop
  calls small, or call it from one place. The GPU's kernels are compiled apart (MSL) and are not
  affected.
- **Issue:** [Vx#4571](https://github.com/vx-lang/Vx/issues/4571). [Vx#3937](https://github.com/vx-lang/Vx/issues/3937) plans internal
  linkage for a private function; `f32_bits_matches` is `pub`, called from other files, so that
  would not cover it. Searches for linkage, internal linkage,
  hidden visibility and dead functions found only [Vx#3937](https://github.com/vx-lang/Vx/issues/3937), [Vx#3321](https://github.com/vx-lang/Vx/issues/3321) (a private function's global
  symbol) and [Vx#3434](https://github.com/vx-lang/Vx/issues/3434) (two objects in one library). [Vx#4293](https://github.com/vx-lang/Vx/issues/4293) (LTO with the runtime) is related.
- **Suggested change:** when vxc builds an executable from one module, give every function but
  `main`, the `extern` ones and those a kernel or the runtime calls by name internal linkage.

### F25. A reference to a field of a `Vec` element cannot be returned

- **Revision:** `a41e74d89a85`, found while writing alpha step A5 (`WorkList::spans`, src/file/work.vx).
- **Reproducer:** `repros/field_of_vec_element.vx`:

  ```sh
  scripts/vxc --run repros/field_of_vec_element.vx
  ```

- **Expected:** prints `7 7`. `v.get_ref(i)` is a `&Item` into the vector's buffer, which the
  caller's `&v` keeps alive, so a reference to one of its fields points there too.
- **Actual:** E4005 on `first_a`, "this returns a value that points into this function's stack
  frame". Returning `v.get_ref(i)` itself compiles, and so does reading a field through it at the
  call (`item(&v, 0).a.get(0)`). The same with the element bound to a local first, and in a method
  of a struct that holds the vector, as `WorkList` is.
- **Workaround:** keep the field in a vector of its own, so the method returns an element, not a
  field of one: `WorkList` holds `pages`, `compressed` and `decompressed` side by side rather than
  one `Vec` of `ChunkPages`.
- **Issue:** [Vx#5405](https://github.com/vx-lang/Vx/issues/5405), open, "check: E4005 refuses a
  reference to a field reached through a local reference or a call". It is not specific to `Vec`:
  `&r.a` fails whenever `r` is a local reference or a call that returns one, and compiles only when
  `r` is a reference parameter. Earlier searches found only other shapes:
  [Vx#4428](https://github.com/vx-lang/Vx/issues/4428) (closed),
  [Vx#4168](https://github.com/vx-lang/Vx/issues/4168) (closed) and
  [Vx#5166](https://github.com/vx-lang/Vx/issues/5166) (open, a test of each borrow rule in each
  construct).
- **Suggested change:** give `&e.field` the provenance of `e` when `e` is a reference.

### F27. A store through a `&mut` after a field moved out of a local struct leaves the flat path

- **Revision:** `a41e74d89a85`, met while adapting securl's ZSTD decoder for alpha step A5b
  (`read_seq_table`, src/codec/zstd.vx): `tests/vx/zstd_vectors.vx` passed, but its flat run said
  that the whole program had gone to the AST code generator.
- **Reproducer:** `repros/store_after_partial_move.vx`:

  ```sh
  VX_FLAT_DBG=1 scripts/vxc --run repros/store_after_partial_move.vx
  ```

- **Expected:** prints `ok` on the flat code generator.
- **Actual:** prints `ok` after "fn take_fields declined at stmt #3: a store to a nested nominal
  field" and "program outside the flat subset; using the AST path". The statement it names is
  `t.ready = true`, the store after `t.symbols = copy.symbols`, which moves a field out of the
  local `copy`. Without that move, nothing is declined. One such function moves every test that
  imports it to the AST code generator, which is slower to compile.
- **Workaround:** replace the whole struct, `*t = copy_fse(default);`, then set the field
  (`read_seq_table`, src/codec/zstd.vx).
- **Issue:** [Vx#4913](https://github.com/vx-lang/Vx/issues/4913), open, "flat codegen: securl's
  decoders run 2 to 15% slower than on the AST path": the same decline in securl's
  `read_seq_table`, which that issue gives as its trigger. Its subject is the speed on the flat
  path once the decline is gone; the decline itself has no issue of its own. Searches for "nested
  nominal field", "partial move" and "type-not-modelled" found only
  [Vx#4378](https://github.com/vx-lang/Vx/issues/4378) (open), another shape: a struct field
  stored from `f()?`.
- **Suggested change:** model the store, or name the moved field and the decline in the message
  without `VX_FLAT_DBG`.

## Investigations

Questions about entries that are fixed or settled, where the fix leaves something unexplained
or a decision rests on an old measurement. Each one says what is measured, what is not known,
how Rust or Zig does it, and what would settle it. None of them blocks the reader. An answer
moves into the entry it belongs to; a new gap in Vx becomes an open item.

Rust numbers are from `rustc 1.94.0` at `-C opt-level=3`. The measurements in this section from
2026-12-02 ran on an Apple M2 Pro (Mac14,9: 6 performance and 4 efficiency cores, a 16-core GPU, 16
GB); older entries ran on an Apple M4 Pro, so compare times only within one machine. This shell runs
under Rosetta, so Rust programs are built and run with `arch -arm64`. No Zig is installed here; the
Zig comparisons say what to run.

### I1. After F13: do sticky errors still pay for themselves?

**Answered at `c764af261852`: yes, keep them. What is left is I6.**

- **The probe:** medians of 5 runs of `probes/result_hot_loop.vx` and its Rust twin
  `probes/result_hot_loop.rs` (20 million reads through a method that is not inlined):

  | Return type | Vx | Rust |
  |---|---|---|
  | `u64` | 12 ms | 12 ms |
  | `Result<u64, i32>` | 40 ms | 40 ms |
  | `Result<u64, BigError>` (40 bytes, the shape of `ParseError`) | 40 ms | 41 ms |
  | `Result<u64, Box<BigError>>` | 40 ms | 40 ms |

  Vx now matches Rust in every row. Before the fix the 40-byte row was 134 ms.
- **The reader:** `benchmarks/thrift_result_skip.vx` skips the wide footer (7,096,318 bytes,
  from `scripts/generate-wide-footer.py`) three ways with the same checks, interleaved, medians
  of 20: the sticky `CompactReader::skip_value`; A, a `Result` from every read down to the
  bytes (THRIFT.md's "before"); and B, a `Result` from every reader method over the `_status`
  byte reads. Before timing, the three must fail the same way (kind and offset) on 4,168 cuts
  of the metadata and 11,607 single-byte changes, and succeed on the whole of it; they do.
  `benchmarks/thrift_result_skip.rs` is the same in Rust (a 40-byte error, a cut check), run
  with `arch -arm64` on the same machine. Ranges of the medians over 6 Vx runs and 3 Rust runs:

  | Skip | Vx | Rust 1.94 |
  |---|---|---|
  | sticky | 14.3–14.4 ms | 13.1–13.2 ms |
  | `Result` per read (A) | 18.8–20.0 ms | 14.6 ms |
  | `Result` per read over `_status` bytes (B) | 18.5–19.3 ms | |
  | `Result` / sticky | 1.3–1.4 | 1.1 |

  Before F13's fix, A took 130 ms, 9 times the sticky skip.
- **Decision:** keep the sticky reader. It is 30% faster than a `Result` per read in Vx, and
  11% faster in Rust as well, so it is a sound design in either language, not only a
  workaround; Zig's error codes with a separate diagnostics value are the same shape. Its cost
  is a discipline, not speed: every decoder checks `status()` before it returns `Ok`
  (THRIFT.md, "Decision").
- **Left open:** Vx's `Result` skip is 27 to 37% slower than Rust's, though its sticky skip is
  within 9%. That is [I6](#i6-why-is-a-result-per-read-slower-in-vx-than-in-rust).
- **Also seen:** `benchmarks/thrift_footer_speed.vx` now decodes the footer in 14.1 to 14.2 ms,
  against 19.5 ms at `c1c1398dd8ad`, with no change to src/file/metadata.vx; the skip is unchanged at
  14.5 ms. Not traced; the nested decoders return plain structs, so F13's fix may not be the
  cause.

### I2. After F5: where does the CPU decode spend its time?

- **Measured** at `c764af261852`: `benchmarks/decode_speed.vx` decodes 64 MiB of `PLAIN` INT32
  in 8 ms against 1 ms for a plain copy of the same bytes. `decode_spans` with `for` loops in
  place of `while` takes the same 8 ms, so F5's fix costs nothing here and the loop is not the
  difference. E1 suggested that most of the time is allocating and zeroing the output.
- **Not known:** how the 7 ms divide between `Vec::zeroed` (a 64 MiB allocation and fill),
  page faults on the output, and the per-value `plain_i32_at` reads; and whether those reads
  vectorize.
- **Rust and Zig:** the Rust form is `bytes.chunks_exact(4).map(|c|
  i32::from_le_bytes(c.try_into().unwrap()))` into a `Vec::with_capacity`, which writes each value
  once with no zero fill; Zig's `std.mem.bytesAsSlice(i32, bytes)` on a little-endian machine is a
  view with no copy at all, when the bytes are 4-byte aligned. Both would bound what Vx could reach.
- **Would settle it:** a Rust `decode_speed.rs` beside the Vx benchmark, and the Vx benchmark
  split into allocation, fill and decode, with the optimized IR of the decode loop checked for
  vector loads as F5's probe does.

### I3. After F2: what does a checked `Vec` access cost its caller?

- **Measured** at `c1c1398dd8ad` (F2): `get` and `set` cost the same as a raw pointer in a
  counted loop, and the loop vectorizes. Vx's fix moved the failure message out of line, but
  each `panic` still costs its caller about 9 calls (F2, "Fix").
- **Not known:** whether those calls matter where a loop does not vectorize, for example a
  `get` inside a branchy decoder: the code they add can push a caller past LLVM's inlining
  threshold, which is how F2 started.
- **Rust and Zig:** Rust's `v[i]` calls one `#[cold]` function, `panic_bounds_check`, with the
  index, the length and a static location. Zig's safety check calls one `panic` with a message
  in safe builds, and nothing in `ReleaseFast`.
- **Would settle it:** the instructions and calls per checked access in the optimized IR of a
  small function, in Vx and in Rust.

### I4. The GPU's view of the mapped file

- **Measured** at `d0d9d25d5c98` (`probes/engines/view_per_batch.vx`, BATCHES.md step 3): a
  view made from a `*const u8` and passed to `transfer` by reference is read in place every
  time; Metal wraps the mapping's pages at each wait, about 1.5 to 3 ms over 64 MiB. A view
  moved into `transfer` takes `vx_metal_map_copy`, which maps a read-only file with no copy
  the first time only (E1, "map 0"): Vx records the pages it gave and never gives them again,
  even after that tensor is freed (`runtime/metal_dispatch.mm`, `FileCopy::given`).
- **On a large file** (BENCHMARKS.md, 1 GB, Apple M2 Pro, `c764af261852`): the GPU's
  `batches` take 1,123 ms for a 1% filter in 15 batches, against 186 ms for one `collect` of the
  same scan. Each batch wraps the whole file at each of its waits.
- **Not known:** whether never giving pages back is intended (two live tensors over the same
  file pages must not alias, but a freed one no longer counts); and how much a view of only the
  pages of a batch's row groups saves, which the large file above now makes worth doing. TODO.md
  lists it.
- **Rust and Zig:** neither has a GPU path in its standard library. With `metal-rs`, the same
  choice is `newBufferWithBytesNoCopy` once per mapping, kept for the life of the mapping,
  which is what a view kept across batches would give.
- **Would settle it:** a reproducer that moves a view of the same pages twice, the first
  tensor freed before the second transfer, for a Vx issue if the copy is not intended; and
  `view_per_batch` over a file of several GiB, whole file against a window per batch.

### I5. After [Vx#1341](https://github.com/vx-lang/Vx/issues/1341): reading into part of a buffer

- **Settled:** [Vx#1341](https://github.com/vx-lang/Vx/issues/1341) closed as complete (F7). `File::read` takes a whole `Vec<u8>` and writes
  from its start, so a loop that fills a buffer in parts reads into a scratch `Vec` and copies
  (`LocalFile::read_range`, src/file/input.vx). There is no `read_exact`.
- **Not known:** whether a writable slice can be written in the library, as `Slice<T>` is:
  `SliceMut<T> { ptr : *mut T, len : i32, borrows : PhantomData<&mut T> }`, made by
  `Vec::slice_mut(&mut self, from, to)`. It is safe only if the checker treats
  `PhantomData<&mut T>` as an exclusive borrow of the `Vec`, which nothing in Vinyl has tested.
- **Rust and Zig:** Rust's `read(&mut buf[filled..])` and `read_exact` write into the tail in
  place; Zig's `file.read(buf[filled..])` and `readAll` do the same with a slice, which in Zig
  carries no borrow at all.
- **Would settle it:** a reproducer that tries to read the `Vec` while a `SliceMut` of it is
  alive; if the checker refuses it, a Vx issue for `read` into a writable slice and
  `read_exact`.

### I6. Why is a `Result` per read slower in Vx than in Rust?

- **Rechecked at `ea0d9e8ca321`** (2026-12-04, Apple M2 Pro): the gap is nearly closed. Ranges
  of the medians of 20 over 3 runs of each, interleaved:

  | Skip | Vx | Rust 1.94 | Vx / Rust |
  |---|---|---|---|
  | sticky | 14.7–14.8 ms | 13.1–13.2 ms | 1.11–1.12 |
  | `Result` per read (A) | 15.3–15.5 ms | 14.7 ms | 1.04–1.05 |
  | `Result` per read over `_status` bytes (B) | 15.6–15.7 ms | | |

  Vx now pays 0.7 ms for the `Result`s, against 4.4 to 5.6 ms before; Rust pays 1.5 ms. The
  range holds [Vx #4485](https://github.com/vx-lang/Vx/issues/4485), "Compile ? so that a Result stays in registers at -O3", which is what
  the notes below suspected; not bisected. This bears on I1's decision: in Vx the sticky reader
  is now 4 to 5% faster than a `Result` per read, not 30%. The IR comparison below was not
  rerun.
- **Measured** at `c764af261852` (I1): the same skip of the wide footer, with the same checks
  and a 40-byte error, medians of 20, interleaved.

  | Skip | Vx | Rust 1.94 | Vx / Rust |
  |---|---|---|---|
  | sticky | 14.3–14.4 ms | 13.1–13.2 ms | 1.09 |
  | `Result` per read | 18.8–20.0 ms | 14.6 ms | 1.27–1.37 |

  The walk itself costs about the same in both languages, so the gap is in the `Result` path:
  Vx pays 4.4 to 5.6 ms for the `Result`s, Rust 1.4 ms.
- **Not known:** where those milliseconds go. F13's notes saw two things before its fix, on the
  same kind of code: each `?` copying the whole `Result` through stack memory (195 `alloca`s in
  `CompactReader::skip_value`, where rustc's version keeps one and writes only the tag and the
  value on success), and each `?` adding a "no match arm produced a value" abort path. F13's fix
  changed how the payload is stored; whether either of those is still there is not checked.
- **Rust and Zig:** rustc returns the 40-byte `Result` through a slot that the caller passes
  (`sret`) and writes only the tag and the value on success; `?` is a compare and a branch.
  Zig's `!T` returns a `u16` error code beside the value, with no payload, so it would be
  closer to the sticky shape.
- **Would settle it:** the optimized IR of `ResultReaderA::skip_value`
  (`benchmarks/thrift_result_skip.vx`, `--emit-llvm` then `opt -O3`, as for F5) against rustc's
  `Checked::skip_value` (`benchmarks/thrift_result_skip.rs`, `--emit=llvm-ir`): `alloca`s,
  copies of the `Result`, and abort paths per `?`. If Vx keeps copies or aborts that rustc does
  not, it is a new open item, with that function as its reproducer.

## Verification notes

Built the pinned compiler (`311a9f4d3459`, 2026-12-07, 74 commits after `ea0d9e8ca321`, the
head of vx-lang/Vx `main`) in the shared snapshot. With the F20 change, `scripts/test-all.sh`
(60 Vx test runs, none off the flat path, the corpus walk, and the Python fixture and corpus
tests with pyarrow 26.0.1) and `scripts/test-gpu.sh` (30 of 30) passed, and
`scripts/probe.sh`, `scripts/probe-file-input.sh` and `scripts/probe-apple-gpu.sh` ran with no
fallback to the AST generator. Every reproducer ran with the flags and packages its entry
gives, the GPU ones with the Apple machine file. F23 was re-timed; I6 was not re-measured.
Changes in Vinyl: `src/exec/cpu.vx` and `src/exec/gpu.vx` no longer name the type of the
pointer from `range_ptr(..)?` (F20).

Built the pinned compiler (`06d0dc17338b`, 2026-12-03, 29 commits after `c764af261852`) in the
shared snapshot. From this revision `vxc` proves contracts with the solver written in Vx and
loads it from `libvx_solver` beside it ([Vx PR #4557](https://github.com/vx-lang/Vx/issues/4557)); cargo does not build that library, so at
first every contract failed with "the library of the Vx solver is missing" (E8001, E8006, E8008,
E8009). `$VX_SNAPSHOT/build.sh` and `scripts/build-vx.sh` now run Vx's
`scripts/build_solver_library.sh` after cargo. Then `scripts/test-all.sh` (60 Vx test runs, none
off the flat path, the corpus walk, and the Python fixture and corpus tests with pyarrow
26.0.1), `scripts/test-gpu.sh` (30 of 30), `scripts/probe.sh`, `scripts/probe-apple-gpu.sh`,
`scripts/probe-file-input.sh` and every reproducer ran. `probes/filter_select.vx` fails under
`scripts/probe.sh`, which does not pass `--package vinyl=src`; run it as F23 shows. F21 was run
with the default solver and with `VX_SOLVER=z3`. Changes in Vinyl: `probes/file_input/io.vx`
uses `std::mmap::mapping_failed` (F9), and `scripts/probe-file-input.sh` expects
`repros/mmap_duplicate_imports.vx` to run on both generators (F10).

Built the pinned compiler (`c764af261852`, 2026-12-02, 13 commits after `d0d9d25d5c98`) in the
shared snapshot. `scripts/test-all.sh` (60 Vx test runs, none off the flat path, and the
corpus walk), `scripts/test-gpu.sh` (30 of 30), `scripts/probe.sh`,
`scripts/probe-file-input.sh` and every reproducer, on both code generators with the flags its
header gives, ran. The F13 probe was timed against its Rust twin. The Python fixture tests did
not run: no Python with pyarrow 26.0.1 on this machine. One change in Vinyl: `decode_spans`
(src/file/pages.vx) uses `for` loops, as F5's fix allows; `benchmarks/decode_speed.vx` is unchanged
at 8 ms for 64 MiB.

Built the pinned compiler (`d0d9d25d5c98`, 2026-12-01, 26 commits after `76d91b803741`) in the
shared snapshot (`$VX_SNAPSHOT/build.sh`). `scripts/test-all.sh` ran the Vx tests and the corpus
walk with no failures, and `scripts/test-gpu.sh`, `scripts/probe.sh`,
`scripts/probe-file-input.sh` and every reproducer ran, on both code generators and with the
Apple machine file where the entry asks. The F5 IR check was redone on both code generators, and
the F13 probe was timed (medians of 5 runs). The Python fixture tests did not run: no Python with
pyarrow 26.0.1 on this machine. No Vinyl source or test needed a change.

Built the pinned compiler (`76d91b803741`, 2026-11-30, 27 commits after `8b955de6e2e5`) in the
shared snapshot (`$VX_SNAPSHOT/build.sh`). `scripts/test-vx.sh` (16 tests, 48 runs), the corpus
walk of `scripts/test-thrift-corpus.sh` (3 runs, no failures), `scripts/probe.sh`,
`scripts/probe-file-input.sh`, `scripts/probe-apple-gpu.sh` and every reproducer ran, and the
F5 IR check was redone. The Python fixture tests did not run: no Python with pyarrow 26.0.1 on
this machine. The probes now print W1007 for an `as` cast that only widens; it is a warning.

Changes in Vinyl: `src/file/input.vx` seeks with `seek_to` and names `FileError::InvalidInput` (F7);
`exec::cpu` reserves the output filter column (F3); `probes/file_input/io.vx` drops the
now-private `vx_file_try_read`; `safe_api.vx` checks `seek_to` and `InvalidInput`; and the F10
bridge reproducer declares `vx_file_seek` and is expected to run on both generators.

Built the pinned compiler (`8b955de6e2e5`, 2026-11-29, 21 commits after `b7c41ef05dfb`) with
`scripts/build-vx.sh`. `scripts/test-vx.sh` and the corpus walk of `scripts/test-thrift-corpus.sh`
(39 runs, no failures), `scripts/probe.sh`, `scripts/probe-file-input.sh`,
`scripts/probe-apple-gpu.sh` and every reproducer ran. The Python fixture tests did not run: no
Python with pyarrow 26.0.1 on this machine. The only change in Vinyl is the F15 rename:
`ParquetScan` is `Scan` again.

Built the pinned compiler (`b7c41ef05dfb`, 2026-11-28, 17 commits after `c1c1398dd8ad`) with
`scripts/build-vx.sh`. `scripts/test-vx.sh` (11 tests, 33 runs), `scripts/probe.sh`,
`scripts/probe-file-input.sh`, `scripts/probe-apple-gpu.sh`, the flat corpus walk of
`scripts/test-thrift-corpus.sh` (no failures) and every reproducer ran. Each reproducer
reports what its entry says. `benchmarks/thrift_footer_speed.vx` compiles; it did not run,
because the wide footer needs pyarrow to generate.

Two changes were needed. `FileError::AlreadyExists` (F7) needed an arm in `src/file/input.vx` and in
`probes/file_input/safe_api.vx`. `ByteReader` now uses `core::ptr::compare_bytes` and
`String::from_bytes` instead of loops that read one byte at a time. `explain` uses
`append_to` and `push_ascii`. See the git log.

Earlier, built the pinned compiler (`c1c1398dd8ad`, 2026-11-27, LLVM 22 from Homebrew `llvm@22`)
with `scripts/build-vx.sh` and reran all probes with the flat and AST generators and
with flat `-O3`, plus `scripts/probe-file-input.sh`, `scripts/probe-apple-gpu.sh`,
`scripts/test-vx.sh` (18 of 18 pass) and every reproducer. The result/error probe prints the same
values on all three runs and reports the flat path. The task probe gives equal sums
with one and four tasks (28 ms and 7 ms in the `-O3` run). The vector probe reports matching sums on every run.
`benchmarks/thrift_footer_speed.vx` ran on a footer from `scripts/generate-wide-footer.py`
(pyarrow 26.0.1 in a scratch virtual environment): 130 ms for the skip with `Result` on every
read, as at `f6870935d3d7`.
Timings are local observations on Apple Silicon, not portable performance guarantees.

The pin moved from `f6870935d3d7` to follow Vx main (87 commits), which fixes F2 and
F12, and makes a `String` from a literal with no `unsafe` (F7). No Vinyl source or test
needed a change.

The pin moved earlier, from `76d68d306ed4` (63 commits), which fixes F11 and
adds `File::map` (F9). A function, method or `extern` function with no `pub` is now
private to its file ([Vx PR #3901](https://github.com/vx-lang/Vx/issues/3901); `pkg` makes one visible to its package, [PR #3954](https://github.com/vx-lang/Vx/issues/3954)). A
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
<vx>/fleet/m4-uma.vx` (`<vx>` is the Vx build, `scripts/vx-dir.sh`), `Memory::HBM` and `across blocks` are rejected (E6025, E6032).
The F6 command and `scripts/probe-apple-gpu.sh` already pass these flags.

## Apple GPU feasibility check (2026-11-16, rechecked 2026-11-28)

Checked Vx `7fb49be57b0e` on this Mac's **Apple M4 Pro, 20 GPU cores** using
Vx's `fleet/m4-uma.vx` for Apple GPU placement (its performance model describes
an M4, so no performance conclusions are drawn from that model). Rechecked at
`a488cc3d976e`, `76d68d306ed4`, `f6870935d3d7`, `c1c1398dd8ad` and `b7c41ef05dfb`: the scan cases and the 2,320 comparison pairs pass in every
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
| `Result<T, ParseError>` where `ParseError` has an `Option` field ([Vx#2901](https://github.com/vx-lang/Vx/issues/2901)) | Correct output, but the flat code generator declines the whole program. See F1. | `probes/result_struct_error.vx` |
| `?` through three levels of calls with that `Result` | Works on both code generators. | `probes/result_struct_error.vx` |
| `Vec<u8>`, `Vec<i64>` in a tight loop | Works. `push` is as fast as in Rust. `get` and `set` are 4x to 6x slower than a raw pointer at `-O3` (F2). `Vec` lacks methods a decoder needs (F3). | `probes/vec_hot_loop.vx` |

## FIXED

### F1. Fixed: a `Result` whose error struct has an `Option` field left the flat code generator

- **Original revision:** `df51035d`
- **Verified fixed at `7fb49be57b0e`, still fixed at `c1c1398dd8ad`:** the reproducer reports `emitted module via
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

### F2. Fixed: `Vec::get` and `Vec::set` were much slower than a raw pointer at `-O3`

- **Original revision:** `df51035d`; unchanged through `f6870935d3d7`.
- **Verified fixed at `c1c1398dd8ad`:** `probes/vec_hot_loop.vx` (50 million `i64` values),
  medians of five sequential `-O3 --run` runs, in milliseconds. All runs report
  `sums agree`.

  | Operation | `Vec` method | Raw pointer | Ratio | At `f6870935d3d7` |
  |---|---|---|---|---|
  | Fill | `set` 12 | 13 | 0.9x | `set` 50 / 13 |
  | Sum | `get` 6 | 6 | 1.0x | `get` 45 / 6 |

  `push` also dropped from 91 ms to 40 ms in the same runs.
- **Reproducer:** `probes/vec_hot_loop.vx`
- **Expected:** `get` and `set` in a counted loop cost about the same as a raw pointer, as
  in Rust or C++.
- **Original behavior** (`df51035d`): `set` 3.6x and `get` 6.4x the raw-pointer time. LLVM
  did not inline `get` and `set` ("too costly to inline (cost=590, threshold=525)"): the
  failure path of `vec_check_index` (`eprintln!` with two numbers plus `panic`) expanded in
  place into 15 runtime calls and `abort`. Vx had no `#[cold]` or `#[inline(never)]`, so the
  library could not move the failure path out of line. `push` was never affected; its growth
  path (`vec_grow`) was already out of line.
- **Former workaround (now optional):** write through `as_mut_ptr()` in `unsafe`, after one
  check of the whole range.
- **Issue:** [Vx#3268](https://github.com/vx-lang/Vx/issues/3268), closed.
- **Fix:** [#3841](https://github.com/vx-lang/Vx/pull/3841) (`63f0c2bb`). Both code
  generators mark a `-> !` function `cold` and `noinline`, Vx's own inliner keeps calls to a
  `noinline` function, and `std/vec.vx` moves the message into `vec_index_out_of_bounds`, a
  `-> !` function. `get` now costs 40 and is inlined, and the loop vectorizes. Each `panic`
  still costs its caller about 9 calls; Vx notes that a separate change can make it one
  runtime call.

### F4. Fixed: `*r as T` cast before dereferencing

- **Original revision:** `df51035d`
- **Verified fixed at `7fb49be57b0e`, still fixed at `c1c1398dd8ad`:** the unchanged reproducer compiles and prints `7`.
- **Reproducer:** `repros/deref_then_cast.vx`
- **Expected:** `*v.get_ref(0) as i64` means `(*v.get_ref(0)) as i64`, as in Rust.
- **Original behavior:** two errors, `Unsupported cast: cannot cast from &u8 to i64` and
  `Cannot dereference non-pointer type`. Neither says that the problem is the order of the
  operators. A byte reader writes this expression often.
- **Former workaround (now optional):** write `(*r) as T`.
- **Issue:** [Vx#3270](https://github.com/vx-lang/Vx/issues/3270)
- **Fix:** [#3294](https://github.com/vx-lang/Vx/pull/3294) (`0b2d4c2b`) makes unary
  operators bind tighter than `as`, matching Rust.

### F5. Fixed: `for i in 0..n` over `i32` kept checks that a `while` loop removes, and did not vectorize

- **Original revision:** `df51035d`; unchanged through `76d91b803741`.
- **Verified fixed at `d0d9d25d5c98`:** in the unchanged probe, `for_i32` no longer calls
  `abort` and has vector code, like the other five loops, on both code generators (LLVM 22,
  `arm64-apple-macosx` / `apple-m1`). All six functions still return `523776`.

  | Loop | Check removed | Vectorized | At `76d91b803741` |
  |---|---|---|---|
  | `for i in 0..n`, `i32` | yes | yes | no / no |
  | `while i < n`, `i32` | yes | yes | yes / yes |
  | `for i in 0..n`, `i64` | yes | yes | yes / yes |
  | `while i < n`, `i64` | yes | yes | yes / yes |
  | `for i in 0..s.len()`, `Slice`, `i32` | yes | yes | yes / yes |
  | `while i < s.len()`, `Slice`, `i32` | yes | yes | yes / yes |

- **Reproducer:** `probes/range_check_elimination.vx`, with `assert(i < n, ..)` inside each
  loop. To inspect optimization (LLVM tools must be on `PATH`; add `--legacy-codegen` for the
  AST code generator):

  ```sh
  scripts/vxc -O3 --emit-llvm probes/range_check_elimination.vx > /tmp/range.mlir
  mlir-translate --mlir-to-llvmir /tmp/range.mlir > /tmp/range.ll
  opt '-passes=default<O3>' -mtriple=arm64-apple-macosx -mcpu=apple-m1 \
    -S /tmp/range.ll -o /tmp/range-opt.ll
  ```

- **Expected:** the `for` loop optimizes as well as the `while` loop. `i < n` is always true
  in `0..n`, so LLVM removes the check.
- **Original behavior:** a `for` over an `i32` range was lowered to an `i64` counter that was
  truncated to `i32` at each use, inside an extra inner loop of one pass. After the truncation,
  LLVM could not prove `i < n`. The check stayed, and a possible `abort` in the loop stopped the
  vectorizer. A loop over a `Slice` was not affected.
- **Former workaround (now optional):** use `while` loops or `i64` indices in hot loops.
- **Issue:** [Vx#3269](https://github.com/vx-lang/Vx/issues/3269), closed.
- **Fix:** [#4411](https://github.com/vx-lang/Vx/pull/4411) (`08150f13`) marks the narrowing of
  a signed `i32` loop counter as exact in both code generators, so LLVM keeps the range facts.

### F9. Fixed: raw `mmap` had no `MAP_FAILED` helper

- **Verified fixed at `06d0dc17338b`:** [Vx PR #4342](https://github.com/vx-lang/Vx/issues/4342) (`952a1af8`, [Vx#3547](https://github.com/vx-lang/Vx/issues/3547)) adds
  `std::mmap::mapping_failed(p)`, which compares with a pointer-width -1, and drops the [Vx#714](https://github.com/vx-lang/Vx/issues/714)
  comments from `std::mmap`, `std::fs` and `std::hash_map`. `probes/file_input/io.vx` now imports
  `std::mmap` and calls `mapping_failed` instead of its own `map_failed`, on all three variants of
  `scripts/probe-file-input.sh`.
- **Original revision / host:** `a488cc3d976e`, 64-bit macOS; rechecked at `c1c1398dd8ad`,
  `b7c41ef05dfb`, `8b955de6e2e5`, `76d91b803741` and `d0d9d25d5c98` (source and probe
  unchanged; the [Vx#714](https://github.com/vx-lang/Vx/issues/714) comments are still in `std/mmap.vx` and `std/fs.vx`).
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
- **Original behavior:** `std::mmap` only declares `mmap`/`munmap`; `std::fs` repeats them.
  Neither provides a shared failure check. `std::mmap` and the `open_c_str` comment in
  `std::fs` still cite [Vx#714](https://github.com/vx-lang/Vx/issues/714) as preventing failure detection, but `core::ptr::eq`, `is_null` and `is_null_mut` work.
  [Vx#714](https://github.com/vx-lang/Vx/issues/714) is closed at the recheck.
- **Former workaround (replaced):** compare with `core::ptr::eq(p as *const i8,
  unsafe { -1i64 as *const i8 })` on this 64-bit host. Null is a different value.
  An untyped `-1` in the probe did not produce the same pointer; use an explicit
  pointer-width sentinel. Do not dereference or unmap a failed result.
- **Workaround from `f6870935d3d7`:** map a whole local file with `File::map` and keep
  the `Mapping` as the owner of the bytes. Use the raw `mmap` check above only for a
  range mapping, which `File::map` does not offer.
- **Issue:** [Vx#3547](https://github.com/vx-lang/Vx/issues/3547), closed by [PR #4342](https://github.com/vx-lang/Vx/issues/4342). It
  covered F9 and F10.

### F10. Fixed: a second declaration of an extern that `std` declares broke the AST generator

- **Verified fixed at `06d0dc17338b`:** [Vx PR #4342](https://github.com/vx-lang/Vx/issues/4342) (`952a1af8`, [Vx#3547](https://github.com/vx-lang/Vx/issues/3547)) keys the AST
  generator's extern declarations on the C name and the parameter types, so identical
  declarations, and ones that differ only in parameter names, become one. `std::fs` keeps its
  `pub` `mmap` and `munmap`. `repros/mmap_duplicate_imports.vx` runs on both generators, and
  `scripts/probe-file-input.sh` now expects it to.
- **Original revision:** `a488cc3d976e`; second case added at `76d68d306ed4`; both rechecked
  unchanged at `c1c1398dd8ad`. [Vx PR #3996](https://github.com/vx-lang/Vx/issues/3996) makes the checker accept a call when any of
  the duplicate declarations is visible, but the AST generator still emits each one.
  [Vx PR #4187](https://github.com/vx-lang/Vx/issues/4187) (`f6503337`) only adds E3072 for two declarations of one C function with
  different types; identical declarations, as in both reproducers, still fail.
  Rechecked at `b7c41ef05dfb`: both reproducers fail on the AST generator as before. [Vx PR #4251](https://github.com/vx-lang/Vx/issues/4251)
  adds three bridge calls to `std::fs` (`vx_file_try_modified_time`,
  `vx_file_try_set_modified_time`, `vx_file_try_create_folder`), so a program that declared one
  of them itself now fails in the same way.
  Rechecked at `8b955de6e2e5`: both reproducers still fail on the AST generator and run on the flat one.
  Rechecked at `76d91b803741`: the first reproducer still fails the same way. The second no
  longer applies as written: `std::fs` made `vx_file_try_read` private and renamed it
  `_vx_file_try_read`, so the old reproducer fails to link on both generators. Rewritten to
  declare `vx_file_seek`, which `std::fs` still declares `pub`, it runs on both generators,
  also when the program calls `File::seek`, which uses the same extern. So do programs that
  declare `vx_file_open`, `vx_file_drop`, `vx_file_try_open` or `munmap` again. A Vx build from
  2026-11-28 (`bf5216a6`, a side branch) also runs the rewritten reproducer, so the old failure
  may have been particular to `vx_file_try_read`; it was not traced. A declaration with another
  type is E3072.
  Rechecked at `d0d9d25d5c98`: unchanged; the first reproducer still fails on the AST generator with
  "redefinition of symbol named 'mmap'", and the rewritten second one runs on both.
- **Reproducers:**
  - `repros/mmap_duplicate_imports.vx` imports `std::fs` and `std::mmap`, then calls
    `mmap`.
  - `repros/fs_duplicate_bridge_extern.vx` imports `std::fs` and declares
    `vx_file_seek` itself; `scripts/probe-file-input.sh` checks that it runs on both
    generators. Until `8b955de6e2e5` it declared `vx_file_try_read`. At `a488cc3d976e`
    `std::fs` did not declare that, and `probes/file_input/io.vx` declared it this way. At
    `76d68d306ed4` `std::fs` declared it for the safe `File::read` (F7).
- **Original behavior:** `--legacy-codegen --run` fails with `redefinition of symbol named
  'mmap'` (until `8b955de6e2e5`, also `'vx_file_try_read'`) and MLIR verification failure. The default
  generator stays flat and runs both.
- **Former workaround:** import only `std::fs`; it already declares both mapping operations
  and every file bridge call. Do not declare an extern that a `std` module you import
  already declares. Ordinary file and mmap checks then pass on both generators.
- **Issue:** [Vx#3547](https://github.com/vx-lang/Vx/issues/3547), closed by [PR #4342](https://github.com/vx-lang/Vx/issues/4342). It
  covered F9 and F10.

### F11. Fixed: `assert(false, ..)` failed the compile, also on a branch that may never run

- **Original revision:** `a488cc3d976e`; unchanged through `76d68d306ed4`.
- **Verified fixed at `f6870935d3d7`, still fixed at `c1c1398dd8ad`:** the unchanged reproducer compiles and prints `ok`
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
  had before a loop. [Vx PR #3956](https://github.com/vx-lang/Vx/issues/3956) (`232d1e8b`, in `c1c1398dd8ad`) closes it; not
  reproduced in Vinyl.

### F12. Fixed: no hexadecimal integer literals

- **Original revision:** `f6870935d3d7`, found while writing the Thrift reader.
- **Verified fixed at `c1c1398dd8ad`:** the unchanged reproducer prints `21 255` on both
  code generators, and stays on the flat path.
- **Reproducer:** `repros/hex_integer_literal.vx`
- **Expected:** hex literals, as in Rust and C. Wire formats are specified in hex: Thrift type
  nibbles, Parquet magic numbers, bit masks.
- **Original behavior:** `let a : u8 = 0x15;` failed to parse with `Unknown element type
  'x15'`, on both code generators; `0xFFu32` failed the same way. The lexer had no radix
  prefixes.
- **Former workaround (replaced):** decimal literals with the hex in a comment
  (`src/file/footer.vx` wrote "PAR1" as `827474256u32`). Vinyl's masks, magic numbers and test
  constants now use hex literals. Tests keep `hex("15 04 00")` for byte sequences, as the
  clearer way to write them.
- **Issue:** [Vx#783](https://github.com/vx-lang/Vx/issues/783), closed.
- **Fix:** [#2823](https://github.com/vx-lang/Vx/pull/2823) (`5f51c1ee`). `0x2A`, `0o52`,
  `0b1010_1010u8` and `1_000_000` parse. A prefixed literal is an integer: a fraction, a
  float suffix or a digit outside its base is a parse error. An out-of-range literal is
  E3045 at its line and column, named as written (`0x1FF`).

### F13. Fixed: a `Result` with a large error type was slow when the call was not inlined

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

- **Verified fixed at `c764af261852`:** medians of 5 runs of the same probe, with its Rust twin
  run side by side (rustc 1.94.0, `-C opt-level=3`); all sums agree:

  | Return type | Vx | Rust |
  |---|---|---|
  | `u64` | 12 | 12 |
  | `Result<u64, i32>` | 40 | 40 |
  | `Result<u64, BigError>` | 40 | 41 |
  | `Result<u64, Box<BigError>>` | 40 | 40 |

  The large error now costs what a small one does, as in Rust. Whether the reader's sticky
  errors still pay for themselves is [I1](#i1-after-f13-do-sticky-errors-still-pay-for-themselves).
  The IR below (195 `alloca`s) was not rechecked.
- **Fix:** [Vx PR #4263](https://github.com/vx-lang/Vx/pull/4263) (`c764af26`), "store the rest
  of an enum payload slot as words, not bytes". It was merged on 2026-12-02 into
  `vx-lang/Vx`, one commit ahead of the fork that `~/dev/vx` fetched from.
- **Rechecked at `d0d9d25d5c98`:** unchanged: 12, 40, 134 and 40 ms (`Box`), medians of 5
  runs; the sums agree.
- **Rechecked at `76d91b803741`:** unchanged: 12, 43, 136 and 41 ms (`Box`), one run of
  `scripts/probe.sh`.
- **Rechecked at `8b955de6e2e5`:** unchanged: 12, 42, 138 and 41 ms (`Box`), medians of 5 runs.
  [Vx PR #4292](https://github.com/vx-lang/Vx/issues/4292) lets LLVM inline `Box::new`; the boxed case stays at the cost of a small error.
- **Rechecked at `b7c41ef05dfb`:** unchanged: 13, 41 and 136 ms. The probe now also returns
  `Result<u64, Box<BigError>>`, the same error behind a pointer: 41 ms, the cost of a small
  error. Medians of 5 runs; all four sums agree on both code generators. [Vx PR #4220](https://github.com/vx-lang/Vx/issues/4220)
  (`Box::get`, `get_mut` and `into_inner`) lets code read a boxed error with no `unsafe`.
- **Rechecked at `c1c1398dd8ad`:** unchanged. Medians of 5 runs: 12, 40 and 133 ms, the
  same as `f6870935d3d7` measured side by side. The reader measurements below are with
  `Result` on every read; the reader now uses the workaround.
- **In the reader:** `benchmarks/thrift_footer_speed.vx` skips the 7.1 MB footer that
  `scripts/generate-wide-footer.py` writes (100 row groups x 1,000 columns) in 130 ms, 54 MB/s.
  pyarrow 26.0.1's `read_metadata` reads the file and decodes the same footer in 36 ms. A scratch
  copy of the skip that keeps a sticky error flag in the reader and returns plain integers
  (with slightly fewer checks) skips it in 10 ms. At `c1c1398dd8ad`, the reader with sticky
  errors and every check skips it in 14.4 ms; the `Result` version still takes 130 ms.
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
  | `Result<u64, Box<BigError>>` | 40 | 41 (at `b7c41ef05dfb`) |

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
- **Boxing the error in Vinyl:** a `Box<ParseError>` would make each failed read allocate,
  and the success path would still check the tag after every call. The sticky reader stays
  faster (14.4 ms). `Box` is an option for the struct-level decoders, which still return a
  `Result`; this has not been measured in the reader.
- **What a fix gives Vinyl:** the probe's large-error case would drop from 136 ms to about
  40 ms. The per-call tag check remains, in Rust as well, so the sticky-error reader (14.4 ms
  on the wide footer) stays faster than per-value `Result` either way.
- **Former workaround, kept as the design (`src/file/thrift.vx`):** keep `Result` at struct boundaries
  and out of per-value reads: a reader with a sticky error (the first error is stored in the reader,
  later reads return 0 and stop every loop). An inlined call is not enough: LLVM keeps an inlined
  `Result` in stack memory too, so `ByteReader` has `_status` forms of `read_u8`, `skip` and
  `read_uleb128` that report failure in a code. See [THRIFT.md](THRIFT.md#measurements).
- **In the metadata decoders** (`src/file/metadata.vx`): the same cost per struct. With a
  `Result<ColumnMetaData, ParseError>` (and the other nested structs) returned from each
  decoder, and two small `Vec`s per column chunk, the wide footer took 45 ms to decode; with
  nested decoders that report to the sticky reader and return plain structs, and no allocation
  per chunk, 19.5 ms. Only the two public entry points return a `Result`.
- **Issue:** [Vx#4138](https://github.com/vx-lang/Vx/issues/4138), closed by the fix.

### F15. Fixed: a direct import did not win over a name seen through another import

- **Original revision:** `c1c1398dd8ad`, found while writing `src/scan.vx`; unchanged at
  `b7c41ef05dfb`.
- **Verified fixed at `8b955de6e2e5`:** `repros/import_name_clash.vx` prints `3` on both code
  generators. The struct `ParquetScan` is `Scan` again, and `tests/vx/scan.vx` and
  `tests/vx/decode.vx`, which import `vinyl::scan` and `std::vec`, pass in every mode.
- **Reproducer:** `repros/import_name_clash.vx` with `repros/import_name_clash/reader.vx`:

  ```sh
  scripts/vxc --package p=repros/import_name_clash --run repros/import_name_clash.vx
  ```

- **Expected:** the program prints `3`: it imports `p::reader`, which declares `Scan`.
- **Original behavior:** "`Scan` is declared by both `core::iter::adapters` and `p::reader`,
  and this module sees both through its imports", on both code generators. A module saw every
  name that its imports saw, at any depth, and a direct import did not win. `std::vec` imports
  `core::iter`, so the standard library's `struct Scan<I, St, F>` reached every file that
  imports `std::vec`.
- **Former workaround (replaced):** the scan struct was `ParquetScan`.
- **Fix:** [#4286](https://github.com/vx-lang/Vx/pull/4286) (`8f86ea95`, issue
  [Vx#4284](https://github.com/vx-lang/Vx/issues/4284)). A module that does not declare a name
  looks at the declarations of its direct imports first, and only when none declares it, at
  what those imports see. This is how a glob import works in Rust.
- **Still open:** two modules that a file imports directly and that both declare one name still
  make it unusable there, and nothing picks one: `p::reader::Scan` does not resolve (E3029) and
  `import p::reader as r` does not parse. So a file that imports both `vinyl::scan` and
  `core::iter` cannot use `Scan`, and the `Host`, `Device` and `Arrow` prefixes of
  [ENGINES.md](ENGINES.md) stay. [Vx#1468](https://github.com/vx-lang/Vx/issues/1468) (choosing
  one) and [Vx#781](https://github.com/vx-lang/Vx/issues/781) (path-qualified names, `use`) are
  open.

### F16. Fixed: a `match` that gave a field of its binding failed code generation without a type

- **Original revision:** `b7c41ef05dfb`, found while writing `src/file/pages.vx`; unchanged at
  `8b955de6e2e5`, `76d91b803741`, `d0d9d25d5c98` and `06d0dc17338b`.
- **Verified fixed at `ea0d9e8ca321`:** `repros/match_payload_field_type.vx` prints `7` on the
  flat code generator (`VX_FLAT_DBG=1` shows "emitted module via the flat path"), on the AST
  code generator and at `-O3`, with and without `: i32` on the `let`. Fixed between
  `06d0dc17338b` and `ea0d9e8ca321`; not bisected. That range holds the code generator's
  change to ask an MLIR type what it is rather than read its text ([Vx #4589](https://github.com/vx-lang/Vx/issues/4589), [#4604](https://github.com/vx-lang/Vx/issues/4604), [#4606](https://github.com/vx-lang/Vx/issues/4606),
  [#4609](https://github.com/vx-lang/Vx/issues/4609), [#4610](https://github.com/vx-lang/Vx/issues/4610), [#4611](https://github.com/vx-lang/Vx/issues/4611) and [#4613](https://github.com/vx-lang/Vx/issues/4613)).
- **Reproducer:** `repros/match_payload_field_type.vx`:

  ```sh
  VX_FLAT_DBG=1 scripts/vxc --run repros/match_payload_field_type.vx
  ```

- **Expected:** prints `7`, on the flat path. The checker accepts the program.
- **Original behavior:** `Codegen Error: ParseType("cannot find the type of the value that this
  `match` gives")`, with the flat and the AST code generator. The `let` had no type, one arm
  gave `d.count` (a field of the arm's binding), and the other arm returned from the function.
  With the type named, the program printed `7`, but the flat code generator declined the
  function ("a match arm whose type cannot be inferred"), so the whole program fell back to the
  AST code generator.
- **Former workaround (removed):** `pages_of` in `src/file/pages.vx` let the arm give the whole
  `DataPageHeader` and read `num_values` after the `match`. It now gives `d.num_values` from the
  arm, and stays on the flat path.
- **Issue:** related to [Vx#2814](https://github.com/vx-lang/Vx/issues/2814), still open. Its
  four cases are arithmetic, literals and an untyped pattern, not a field of a binding.

### F18. Fixed: a tensor moved from GPU memory to CPU memory stopped the program when dropped outside its scope

- **Original revision / hardware:** `b7c41ef05dfb`, Apple M4 Pro with `fleet/m4-uma.vx`, found
  while trying the `Executor` trait (ENGINES.md, E2); unchanged at `8b955de6e2e5`,
  `76d91b803741`, `d0d9d25d5c98` and `311a9f4d3459` (SIGABRT).
- **Verified fixed at `92adf25c94fe`** (Apple M2 Pro): the reproducer prints `first 0` and exits
  0 on the flat code generator, the AST code generator and at `-O3`; so do a function that
  returns a struct holding the transferred tensor and a struct field dropped in a scope of its
  own. Fixed by Vx `422fcef35` ([#4902](https://github.com/vx-lang/Vx/issues/4902), "on Apple, a transfer to CPU memory gives memory from
  malloc"), which closed [Vx#4267](https://github.com/vx-lang/Vx/issues/4267). On Apple, a transfer to CPU memory gave pages from `mmap`
  under a Metal buffer, and the `free` that drops a tensor in CPU memory aborted on them. It now
  gives memory from `malloc`, as the CUDA runtime does.
- **Reproducer:** `repros/transferred_tensor_leaves_its_scope.vx`:

  ```sh
  scripts/vxc --host default --machine "$(scripts/vx-dir.sh)/fleet/m4-uma.vx" --run repros/transferred_tensor_leaves_its_scope.vx
  ```

- **Expected:** prints `first 0` and exits 0.
- **Original behavior:** printed `first 0`, then SIGABRT, on both code generators. Two other
  forms failed in the same way: a struct field that held the tensor (`HostColumn { values:
  transfer(..) }`), and a function that returned a struct holding it. The same program with
  `VX_METAL=0` exited 0, and so did one that kept the transferred tensor in the scope that made
  it.
- **Former workaround (removed):** `to_host` in `src/exec/gpu.vx` copied each transferred
  tensor into a tensor made on the CPU, in the scope of the transfer, at the cost of a copy of
  the column. It now keeps the transferred tensor.
- **Issue:** [Vx#4267](https://github.com/vx-lang/Vx/issues/4267), closed by [#4902](https://github.com/vx-lang/Vx/issues/4902).
  [Vx#3200](https://github.com/vx-lang/Vx/issues/3200) (a tensor field of a
  struct cannot be used from a device region) is related, but is a check error, not an abort.

### F20. Fixed: a tensor view of a pointer from `?` got the wrong element type on the flat path

- **Original revision:** `76d91b803741`, found while writing the work list (`decode_planned`,
  now in `src/exec/cpu.vx`); unchanged at `d0d9d25d5c98`, `06d0dc17338b` and `ea0d9e8ca321`.
- **Verified fixed at `311a9f4d3459`:** `repros/view_of_pointer_from_question_mark.vx` prints `7`
  on the flat code generator (`VX_FLAT_DBG=1` shows "emitted module via the flat path"), on the
  AST code generator and at `-O3`. Fixed between `ea0d9e8ca321` and `311a9f4d3459`; not
  bisected, and no Vx PR names [Vx#4396](https://github.com/vx-lang/Vx/issues/4396). That range holds the flat code generator's change to
  keep tensor types, struct field types and function signatures as values rather than text
  ([Vx #4692](https://github.com/vx-lang/Vx/issues/4692), [#4698](https://github.com/vx-lang/Vx/issues/4698) and [#4723](https://github.com/vx-lang/Vx/issues/4723)).
- **Reproducer:** `repros/view_of_pointer_from_question_mark.vx`:

  ```sh
  VX_FLAT_DBG=1 scripts/vxc --run repros/view_of_pointer_from_question_mark.vx
  ```

- **Expected:** prints `7` on the flat path. `address(v)?` gives a `*const u8`, and
  `tensor_view_1d(p, 4)` is a view of `u8`, which `head(&t)` takes.
- **Original behavior:** printed `7`, but only after "program outside the flat subset; using
  the AST path". The flat code generator made the view a `memref<?xf32>` and cast it to
  `memref<?xi8>` for the call, and the MLIR did not parse (`vx-opt`: "'memref.cast' op operand
  type 'memref<?xf32>' and result type 'memref<?xi8>' are cast incompatible").
- **Former workaround (removed):** `decode_planned` in `src/exec/cpu.vx` and the GPU driver in
  `src/exec/gpu.vx` named the pointer's type (`let p : *const u8 = ...?;`). Both now leave it
  out, and stay on the flat path.
- **Issue:** [Vx#4396](https://github.com/vx-lang/Vx/issues/4396), still open when this was
  verified. Related to [Vx#4378](https://github.com/vx-lang/Vx/issues/4378), which has a
  different cause.

### F22. Fixed: a `match` on an enum from a `Vec` element left the flat path

- **Original revision:** `d0d9d25d5c98`, found while writing `batches` (`ScanPlan::filter_is_output`,
  src/scan.vx); unchanged at `375390d4b6d8`.
- **Verified fixed at `a41e74d89a85`:** the reproducer prints `2 2 1`, then `2`, and
  `VX_FLAT_DBG=1` shows "emitted module via the flat path"; it prints the same on the AST code
  generator and at `-O3`.
- **Reproducer:** `repros/match_enum_from_vec_element.vx`:

  ```sh
  VX_FLAT_DBG=1 scripts/vxc --run repros/match_enum_from_vec_element.vx
  ```

- **Expected:** prints `2 2 1`, then `2`, on the flat path. `h.items.get_ref(0).role` is a
  `Role`, a payload-free enum that is `Copy`, as `h.role` is.
- **Original behavior:** the right output, but only after "declined direct: no flat lowering for a match
  subject that is not a number or a bool" and "program outside the flat subset; using the AST
  path". A `match` on `h.role`, a field of the holder, stays flat. A `match` on the element's
  field is declined, also after `let r = h.items.get_ref(0).role;`. Passing that field to a
  function that matches its parameter stays flat. In Vx, `lower_match` (`src/hir/flatten.rs`)
  loads the tag of a subject read through a reference only when the subject's AST type is a
  reference; here the AST type is `Role` and the lowered value is a pointer to the field, so the
  subject is neither a number nor a bool.
- **Former workaround (removed):** take the value as a parameter: `is_output_and_filter(c.role)`
  in src/scan.vx and `is_gpu(o.engine)` in cli/app.vx. `ScanPlan::filter_is_output` and
  `uses_gpu` now match the field directly, and every test stays on the flat path.
  `scripts/test-vx.sh` shows a fallback, which is how this was found.
- **Issue:** [Vx#4477](https://github.com/vx-lang/Vx/issues/4477), "a match on an enum field of a
  struct falls back to the AST code generator", filed on 2026-12-02 and closed by the fix. The
  searches when this entry was written (the decline message, a flat-path `match` on an enum,
  `get_ref`) missed it and found only other shapes ([Vx#4153](https://github.com/vx-lang/Vx/issues/4153) and [Vx#2814](https://github.com/vx-lang/Vx/issues/2814), closed and open).
- **Fix:** Vx PR [#4478](https://github.com/vx-lang/Vx/pull/4478) (`462ab28d5`, for
  [Vx#4477](https://github.com/vx-lang/Vx/issues/4477)): `load_field` gives a field of an enum
  with no payloads the type `i32`, its stored tag, as a local or a parameter of the enum has.

### F24. Fixed: an `if` as the extent of a generic tensor failed on the AST code generator

- **Original revision:** `92adf25c94fe`, found while writing alpha step A2 (`room` in
  src/exec/cpu.vx); unchanged through `2812101afda5`.
- **Verified fixed at `a38be4acc5c6`:** the reproducer prints `5 0` on the AST code generator, as on
  the flat one.
- **Reproducer:** `repros/generic_tensor_if_shape.vx`:

  ```sh
  scripts/vxc --legacy-codegen --run repros/generic_tensor_if_shape.vx
  scripts/vxc --run repros/generic_tensor_if_shape.vx
  ```

- **Expected:** both print `5 0`.
- **Original behavior:** the flat code generator printed it. The AST code generator stopped with
  "'arith.index_cast' op requires the same shape for all operands and results" and "MLIR
  verification failed". It needed all three: a function generic over the element type
  (`Tensor<T, [?]>`), an extent that is an `if` expression, and the AST code generator. The same
  `if` with an `i64` element type built, and so did the generic function with the extent bound
  to a `let` first.
- **Former workaround (removed):** bind the extent to a `let` before `Tensor<T, [?]>::new`. `room`
  in src/exec/cpu.vx now writes the `if` in the shape, and every test passes on all three code
  generators. `scripts/test-vx.sh` runs every test on both code generators, which is how this
  was found.
- **Issue:** [Vx#4963](https://github.com/vx-lang/Vx/issues/4963), filed 2026-12-09 and closed by
  the fix on 2026-12-22. Searches of the Vx issues before it was filed, for `index_cast`, the
  verifier's message, "MLIR verification failed", and generic tensors on the AST code generator,
  found only other shapes ([Vx#4266](https://github.com/vx-lang/Vx/issues/4266), closed, a tensor
  literal that holds the variable of an `i64` loop).
- **Fix:** Vx PR [#5641](https://github.com/vx-lang/Vx/pull/5641) (`a69a5bb9e`), "codegen: an if
  expression can set a generic tensor's extent".

### F26. Fixed: a `match` binding named like the `let mut` it is assigned to failed on the AST code generator

- **Original revision:** `a41e74d89a85`, found while writing alpha step A5 (`walk_pages`,
  src/file/pages.vx): `scripts/test-vx.sh` runs every test on both code generators, and the 8
  tests that walk pages failed on the AST one. Unchanged at `2812101afda5`.
- **Verified fixed at `a38be4acc5c6`:** the reproducer prints `7` on the AST code generator, as on
  the flat one.
- **Reproducer:** `repros/match_binding_named_like_let_mut.vx`:

  ```sh
  scripts/vxc --legacy-codegen --run repros/match_binding_named_like_let_mut.vx
  scripts/vxc --run repros/match_binding_named_like_let_mut.vx
  ```

- **Expected:** both print `7`.
- **Original behavior:** the flat code generator printed it. The AST code generator stopped with
  "'llvm.load' op operand #0 must be LLVM pointer type, but got '!llvm.struct<"H", (i32, i32)>'"
  and "MLIR verification failed". It needed a `let mut d` of a struct type, assigned a `match`
  whose arm binds `d` too; with the binding named `h` it built.
- **Former workaround (removed):** `walk_pages` keeps a data page's `rows` and `encoding` as
  numbers rather than a `DataPageHeader`. The code stays, with no comment about F26: a
  `let mut` header would need a placeholder value, and since `2812101afda5` only
  src/file/metadata.vx can build one (its fields are `pub get`). Two numbers are the plainer
  shape either way.
- **Issue:** [Vx#4827](https://github.com/vx-lang/Vx/issues/4827), "legacy codegen: a match
  binding named like an earlier `let mut` fails MLIR verification", still open: no Vx commit
  names it.
- **Fix:** not identified. The likely change is Vx PR
  [#5703](https://github.com/vx-lang/Vx/pull/5703) (`1770c5941`), "the legacy code generator
  finds each local by its ID", which replaced the name-keyed tables of locals; it was not
  bisected.
