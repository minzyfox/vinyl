---
name: vx-idioms
description: Best practices for idiomatic Vx. Use when you design, write or review Vx code (a .vx file) of more than a few lines. Examples are library code, an example program, a starter project and a benchmark. It covers capabilities (which rights a function gets) and provenance (where a reference points, and where a value came from). It also covers errors, ownership, contracts, tasks, devices and unsafe code. It assumes the code compiles; it is about making working code good Vx.
---

# Idiomatic Vx

First make the program compile with `vxc`. This skill makes it good Vx.

Each rule below comes from the Vx book, whose programs the Vx test suite compiles. When a rule
and the compiler disagree, the compiler is right: follow the compiler, and report the difference
to the Vx project.

Two programs in the `examples/` folder next to this file show several rules together. Both
compile and run with `vxc`:

- `examples/capabilities.vx`: narrow rights, a right of your own, and lending a right.
- `examples/contracts.vx`: `requires`, a type invariant, `-> !` and a borrow clause.

## The five ideas behind the rules

1. **A signature is the whole contract.** The compiler checks each function body on its own and
   in parallel. So it reads a call from the callee's signature only. Put each fact that a caller
   needs in the signature: types, `requires`, `ensures`, borrow clauses and rights.
2. **Authority is a value.** Code can open a file, use the network or print only with a right
   that its caller gave it. There is no global way to do these things.
3. **Nothing happens without text.** No implicit conversion, no hidden copy between memories, no
   unwinding, no `async`. A reader finds each cast, each `transfer` and each `unsafe` in the source.
4. **A bug stops the program.** A `Result` is for an error that the program can handle. A
   `panic` is for a bug. A panic does not unwind, and nothing can catch it.
5. **Prove first, check at run time second.** Use `requires` and `ensures` where the prover can
   prove the fact. Use `assert` only for a fact that it cannot prove.

## Capabilities

A capability is a value that gives the right to do one thing. `fn main(root : Root) -> i32` gets
every right of the program (`Root`, in `std::root`):

| Field of `Root` | Type | The right to |
| --- | --- | --- |
| `root.files` | `Files` | open, remove and inspect files |
| `root.network` | `Network` | connect, bind and look up names |
| `root.env` | `Environment` | read environment variables |
| `root.processes` | `Processes` | start other programs |
| `root.stdin`, `root.stdout`, `root.stderr` | `Stdin`, `Stdout`, `Stderr` | read input, write output |

The command line is data, not a right. Take it as a second parameter of `main`:
`fn main(root : Root, args : Vec<String>) -> i32`.

Rules:

- **Give each function the narrowest right that it needs.** Pass `&Folder`, not `&Files`, to code
  that reads one folder. Pass a `PendingFile` to code that writes one output file later. Give no
  right to a parser, a decoder or other code that reads untrusted input.
- **Pass a right by reference.** Write `fn load(models : &Folder)`. Only `main` holds `Root` by
  value.
- **In a library, print with `print_s!` and `println_s!`.** They take a `Stdout` or a `Stderr`.
  `print!` and `println!` need no right. Use them only in `main`, tests and examples.
- **Treat `&Processes` as every right.** The compiler does not check the program that it starts.
- **Make your own right with a type invariant.** A struct with `invariant true` can be built only
  in its own file. A struct moves, so other code cannot copy it.
- **Lend a right for one request.** Keep the value in your frame, and pass a `&Cap` to a
  `fn(&Cap) -> R`. A `fn` captures nothing, so it cannot keep the right. Give a right by value
  only when it lasts as long as the program.
- **Keep trusted code small.** `unsafe`, `extern`, `extern impl`, `unsafe impl` and `mlir!` are
  trusted code: they can forge any value. Put them in few files. `vxc --audit` lists each use.
  A program that uses a package can refuse trusted code in it with `vxc --no-trusted-code NAME`.

The Vx book's chapter on files, input and time has the API of each right.

## Provenance

Provenance is where something came from. Vx tracks it in four places.

### Where a returned reference points

Vx has no lifetimes. When a function returns a reference, the compiler finds which arguments the
result points into from the function body. It cannot follow a method call or recursion. Then it
assumes that the result points into each argument, and the caller keeps every argument borrowed.

- **Write a borrow clause on each public function that returns a reference.** For example,
  `ensures !reaches(return, *key)` says that the result does not point where `key` points. The
  compiler checks each `!` clause against the body (E4016).
- **Ask the compiler for the clauses.** `vxc --print-borrow-clauses file.vx` prints each `!`
  clause that it can prove. Copy the ones that you want to promise.
- **Why it matters:** without a clause, a change to the body can change which callers compile.
  A clause makes the signature the contract again.
- The clauses are `points_into(return, *p)`, `reaches(return, *p)` and `keeps(p)`. Their meanings
  are in "Borrow clauses", in the Vx book's chapter on contracts.

### Where a value came from

- **Use a type invariant for a value that must be checked.** Only the file of the type can build
  a value, write a field or take a `&mut` to a field (E8014). Give the file one function that
  checks the input and builds the value. Other code then cannot hold an unchecked value.
- **Use `Verified<T>` to keep "checked" and "unchecked" as different types.** A function that
  takes a `Verified<T>` cannot get a plain `T` by mistake.
- **Do not let a `safe extern` function make such a value.** C code does not keep the invariant,
  and the compiler refuses it (E8015).

### Where an error came from

- **End a checking function with `at : Caller`** (`import core::panic;`). A call that leaves the
  argument out passes its own file, line and column. Pass `at` to `panic(msg, at)`, so that the
  message names the caller's line, not the line of the check.
- A wrapper gives its own `at` to the next call, so the report names the first caller.

### Where a figure in a machine file came from

Give each figure in a machine file a comment that says its source:

- `spec:` a vendor document, with its name.
- `measured:` an instrument, with a reference to the log.
- `policy:` a value chosen to steer the compiler. It is not a claim about the machine.

A reader, and a later change, can then tell a fact about the machine from a choice.

## Errors

- **Return `Option<T>` or `Result<T, E>` from a function that can fail.** Make `E` an enum of
  your own, with one variant for each way to fail.
- **Pass an error up with `?`.** `?` does not convert the error. Convert it with
  `map_err(| e : Inner | -> Outer { .. })` first. Write the result type of the closure, or the `?`
  reports a wrong E3063.
- **`?` takes only a `Result`.** Convert an `Option` with `o.ok_or(e)?`.
- **Use `expect("what went wrong")`, not `unwrap()`.** The message tells the reader the bug.
- **Use `-> !` for a function that always stops the program.** Do not write `ensures false`. The
  prover uses `-> !` to end a path, and it does not use `ensures false`.
- **Do not plan for recovery from a panic.** For a server that must survive a bug in one request,
  run requests in worker processes. A Vx function that C calls returns an error code and does
  not panic.

## Ownership

- **Borrow by default.** Take `&T` to read and `&mut T` to change. Take `T` by value only when
  the function keeps the value or consumes it.
- **A borrow ends at its last use.** Order the statements so that a borrow is not used after a
  write to the same variable.
- **Let `Drop` free resources.** `Vec`, `Box`, `String`, `File` and the sockets free themselves.
  To end a value early, call `drop(x)` from `core::mem`.
- **`let _ = e;` keeps the value to the end of the block.** In Rust it drops the value at once.
- **Box a recursive type:** `next : Box<Node>`. Each type must have a size before any body is
  checked.
- **Do not add `Arc` by habit.** A task can borrow the locals of the function around its `tasks`
  block. Use `Arc` only for a value that must outlive the block.

## Types and numbers

- **Write the type of each integer variable that is not `i32`:** `let mut total : i64 = 0;`. An
  integer with no written type is `i32`, and Vx does not guess from later use.
- **Convert with `as` and know what it does.** A cast to a narrower integer wraps: `300 as u8` is
  44. A cast to `usize` stops the program when the value does not fit.
- **Put a fixed size in the type.** `Tensor<f32, [N]>` with `const N : i32` makes a wrong length
  a compile error. Use `?` only for a size that the program gets at run time, and name it (`?n`) when a
  contract needs it.
- **Prefer `Tensor<T, [N]>::new()`, which sets each element to zero.** Use `unsafe { ..::uninit() }` only when
  the code then sets each element, before it reads any.
- **Use the exact float methods by default.** Use `fast_exp` and `fast_tanh` only in a GPU
  kernel where they take much of the time and a small error does not matter. Test such code with
  a tolerance.

## Contracts

- **Put a precondition in `requires`, not in a comment.** The compiler then checks each call
  (E8006).
- **State what a caller can rely on in `ensures`.** A function with no `ensures` promises nothing,
  and the prover knows nothing about its result.
- **Put a fact about data in a type invariant**, such as `invariant lo <= hi,`.
- **When the prover cannot prove a true fact, give it a step.** Add an `assert`, an `if` that ends
  in a `-> !` call, or a loop `invariant`. Do not remove the contract.
- The prover reasons about `+`, `-`, `*`, `%`, comparisons and `&&`, `||` and `!`. It ignores a
  fact with division. A loop gives the prover only its invariants and its exit condition.

## Tasks

- **Write the program in order first, and keep it.** Compare the parallel result with it.
- **Choose the shape:** an `across` loop for the same work on each element, `spawn` in a `tasks`
  block to split the data, `run_jobs` for jobs of different length, or channels for a pipeline.
- **Use a channel when you are not sure.** It gives each value one owner.
- **Make the result independent of the order of the tasks.** Give each result its job number.
  Add floating-point numbers in job order, not in the order that they arrive.
- **A task that can fail returns a `Result`.** A failed task cancels the other tasks of its block.
- **Ask for the memory order that the code needs:** `Relaxed` for a counter, `Release` and
  `Acquire` to pass data with a flag, and `SeqCst` only when several flags need one order.
- **Do not hold a `Mutex` while the task waits for a channel.** Drop the original `Sender` after
  you clone it, or the `recv` loop does not end.
- **Test each parallel program four ways:** the default runtime, `VX_TASK_RUNTIME=shared`,
  `VX_TASK_SEED=1`, `2` and more, and `vxc --sanitize=thread`.
- The Vx book's chapter on writing parallel code has a table that maps each need to a tool.

## Devices and memory

- **Put the memory in the type:** `Tensor<f32, [4], Memory::NPU_HBM>`.
- **Write each `transfer`, also on unified memory where it costs nothing.** A reader must see
  where data lives from the source.
- **Transfer the data before the `spawn on`.** A device region uses only data that the device
  can reach.
- **For a helper that both host and device code call, make the function generic over the
  topology.** A plain function belongs to the host (E6001).
- **Call `.wait()` on each `transfer_async` token** (E6036).
- **Compile for a real machine:** `--machine <file> --host default`. Run a GPU program with
  `CUDA_VISIBLE_DEVICES=` too. The CPU copy of each kernel must give the same result.

## Unsafe code and FFI

- **Keep each `unsafe` block small**, and put a comment before it that says why the block is safe.
- **Mark a function `unsafe fn` when a caller can break it** with an input that the compiler
  cannot check, such as a dangling pointer or a wrong length. A function that checks its inputs
  is safe, also when its body uses `unsafe`.
- **State the caller's duty in pointer clauses:** `requires valid(p, n)`,
  `requires initialized(p, n)`, `requires !overlaps(p, q, n)`, and `ensures !frees(p)`.
- **Write `extern impl` for an impl in a file that does not declare the type.** A review then
  finds it.
- `unsafe` does not allow a host read of device memory. That stays a compile error.

## Style

- **Format each file with `vx-format`,** the formatter of the Vx toolchain: `vx-format <file>`.
  It reads the project's `vx-format.toml` when there is one. Do not use `clang-format`.
- **Name things for what they are.** Use full words for functions and types, and give one thing
  one name.
- **Write a `///` doc comment on each public function.** Say what it gives, when it fails, and
  which right it needs.
- **Write `pub` only for what other files call.** Use `pkg fn` for a function that only the
  files of the same package call.
- **Import only the modules that the file uses.**

## Checklist for a review

1. Does each function get only the rights that it uses? Does a library print with `println_s!`?
2. Does each public function that returns a reference have its borrow clauses?
3. Does each fallible function return a `Result` with an error enum? Is each `unwrap` an `expect`
   with a message?
4. Is each precondition a `requires`, and each fact about data a type invariant?
5. Has each integer variable that is not `i32` a written type? Does each `as` cast give the
   right value for every input?
6. Is each `transfer` written, and each `transfer_async` token waited for?
7. Is the parallel result the same in each order, and was it tested in the four ways?
8. Is each `unsafe` block small and explained? Does `vxc --audit` list only the trusted code that
   you expect?
9. Did `vx-format` run, and does the program compile with no warnings?
