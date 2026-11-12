# Friction log

Each entry is one thing in Vx that made the reader harder to write, slower, or less safe.
Each entry names the Vx revision it was reproduced on, a minimal reproducer, and a Vx
issue. "Issue: to file" means that a search of vx-lang/Vx found no issue yet.

Run a probe or a reproducer with the pinned compiler:

```sh
scripts/build-vx.sh                      # once, and after vx-revision.txt changes
scripts/probe.sh                         # every probe in probes/, on both code generators
VX_FLAT_DBG=1 scripts/vxc --run repros/<file>.vx
```

## Feature checks (Phase 0)

Checked on Vx `df51035d`, on an Apple Silicon Mac, with the JIT (`--run`).

| Feature the plan needs | Result | Probe |
|---|---|---|
| Start CPU threads, and share read-only data and a work queue between them | Works. A `tasks` block gives each `spawn` its own OS thread. Tasks borrow a `&Vec<u8>` and two `AtomicI64`s. The sum is the same with 1 and 4 tasks. 4 tasks are 4x faster (26 ms to 6 ms at `-O3`). | `probes/tasks_page_queue.vx` |
| `Result<T, ParseError>` where `ParseError` has an `Option` field (Vx#2901) | Correct output, but the flat code generator declines the whole program. See F1. | `probes/result_struct_error.vx` |
| `?` through three levels of calls with that `Result` | Works on both code generators. | `probes/result_struct_error.vx` |
| `Vec<u8>`, `Vec<i64>` in a tight loop | Works. `push` is as fast as in Rust. `get` and `set` are 4x to 6x slower than a raw pointer at `-O3` (F2). `Vec` lacks methods a decoder needs (F3). | `probes/vec_hot_loop.vx` |

## Entries

### F1. A `Result` whose error struct has an `Option` field leaves the flat code generator

- **Revision:** `df51035d`
- **Reproducer:** `repros/result_error_with_option_field.vx`
- **Expected:** the program stays on the flat code generator.
- **Actual:** `declined main: an enum with no modelled instance layout`. The whole program
  then uses the AST code generator. The reader's error type has this shape, and almost
  every function returns it, so the whole reader would leave the flat path. With an enum
  field and plain integer fields, the program stays on the flat path.
- **Workaround:** store the column and the page as `i32` with -1 for "not known", in place of
  `Option<i32>`. Change it back when the issue is fixed.
- **Issue:** [Vx#2901](https://github.com/vx-lang/Vx/issues/2901) (open). Reproducer and use case added
  as a [comment](https://github.com/vx-lang/Vx/issues/2901#issuecomment-6812056461).
- **Suggested change:** model the layout of a struct with an `Option` field when it is the
  payload of a `Result`.

### F2. `Vec::get` and `Vec::set` are much slower than a raw pointer at `-O3`

- **Revision:** `df51035d`
- **Reproducer:** `probes/vec_hot_loop.vx` (50 million `i64` values)
- **Expected:** `get` and `set` in a counted loop cost about the same as a raw pointer, as
  in Rust or C++.
- **Actual** (`-O3`, milliseconds):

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

- **Cause:** LLVM does not inline `get` and `set`: "too costly to inline (cost=590,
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

### F3. `Vec` uses `i32` for lengths and indices, and has no `reserve` or `set_len`

- **Revision:** `df51035d`
- **Reproducer:** `stdlib/std/vec.vx` in Vx: `with_capacity(capacity : i32)`,
  `len() -> i32`, `get(index : i32)`.
- **Expected:** lengths of 2^31 and more. A Parquet column of a large file can have more
  than 2^31 bytes (for example the data buffer of a string column).
- **Actual:** a `Vec` cannot hold 2^31 elements or more. There is also no `reserve`,
  `resize`, `set_len` or `extend_from_slice`, which a decoder uses to size an output once and
  fill it with a copy.
- **Workaround:** allocate large buffers with `malloc` through FFI, in an owning type with
  `Drop`. Check every size against 2^31 until then.
- **Issue:** [Vx#3271](https://github.com/vx-lang/Vx/issues/3271)
- **Suggested change:** `i64` lengths and indices, and the four methods above.

### F4. `*r as T` casts before it dereferences

- **Revision:** `df51035d`
- **Reproducer:** `repros/deref_then_cast.vx`
- **Expected:** `*v.get_ref(0) as i64` means `(*v.get_ref(0)) as i64`, as in Rust.
- **Actual:** two errors, `Unsupported cast: cannot cast from &u8 to i64` and
  `Cannot dereference non-pointer type`. Neither says that the problem is the order of the
  operators. A byte reader writes this expression often.
- **Workaround:** write `(*r) as T`.
- **Issue:** [Vx#3270](https://github.com/vx-lang/Vx/issues/3270)
- **Suggested change:** give the unary `*` a higher precedence than `as`, as Rust does. If
  the current order is on purpose, make the error say "write `(*r) as T`".

### F5. `for i in 0..n` over `i32` keeps checks that a `while` loop removes, and does not vectorize

- **Revision:** `df51035d`
- **Reproducer:** a function with `assert(i < n, ..)`, called from a loop over `0..n`
  (`-O3`, then `opt -passes=default<O3>` on the translated IR):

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
