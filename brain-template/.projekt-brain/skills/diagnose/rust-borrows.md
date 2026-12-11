# Rust borrow and lifetime errors: ranked repairs

`rustc --explain E0xxx` gives the rule. This file gives the **ranked repairs** rustc will not rank for you. Read the full message first - the `note:` and `help:` spans usually name the exact conflicting borrow.

Two standing rules: **`clone()` is a decision, not a reflex** - it is a legitimate fix, but take it after the cheaper structural ones and say why. **`unsafe` never fixes a borrow error**; it only hides the question the checker asked.

## Sync

### E0502 - cannot borrow as mutable, also borrowed as immutable
1. **Shorten the immutable borrow.** Non-lexical lifetimes end a borrow at its last use: move the mutation after that use, or wrap the read in `{ }`.
2. **Copy the value out** before mutating, when it is small and `Copy`: `let n = v.len(); v.push(n);`
3. **Split the borrow.** Disjoint struct fields can be borrowed separately - destructure instead of going through `&self`. For slices, `split_at_mut`; for two elements, index arithmetic.
4. **Clone the read value** before taking the mutable borrow.
5. **Interior mutability** (`RefCell`) only when the structure genuinely needs it - it moves the check to runtime and can panic.

### E0499 - two mutable borrows at once
1. `iter_mut()` once instead of indexing twice.
2. `split_at_mut` / `split_first_mut` for disjoint slice halves.
3. Destructure into disjoint fields.
4. Sequence the two mutations so their borrows do not overlap.

### E0382 - use of moved value
1. **Borrow instead of moving**: pass `&x` when the callee does not need ownership.
2. **`iter()` not `into_iter()`** when the loop should not consume the collection.
3. **Derive `Copy`** if the type is small and genuinely value-like.
4. **Clone** when the consumer really does need its own copy.

### E0597 / E0515 / E0716 - does not live long enough
- **E0716** (temporary dropped while borrowed) is almost always fixed by **binding the temporary**: `let s = make(); let r = &s;` instead of `&make()`.
- **E0515** (returning a reference to local data): return the **owned** value (`String`, `Vec<_>`) rather than `&str`/`&[_]`.
- **E0597**: **lift the owner** - declare the storage in the outer scope so it outlives the reference. Failing that, invert control and take a callback (`fn with_x(f: impl FnOnce(&X))`) so the caller never holds the reference.
- Adding lifetime parameters is the *last* move, not the first: if a `'a` has to be threaded through several types to compile, the ownership split is usually wrong.

## Async

The sync repairs above still apply, but these are the cases that actually bite in a tokio or Tauri codebase, and where `--explain` helps least.

### `tokio::spawn` requires `'static + Send`
Message: "borrowed data escapes outside of method", or "argument requires that `'1` must outlive `'static`". The task may outlive the caller, so it cannot borrow from it.
1. **Give the task owned data**: clone what it needs *before* the `async move` block.
2. **`Arc<T>`** for shared read-only data; clone the `Arc`, not the payload.
3. **Restructure** so the task owns its inputs outright.
4. `JoinSet` does **not** relax `'static`, and `std::thread::scope` is sync-only - neither is an escape hatch here.

### Future is not `Send`
Something non-`Send` is held **across an `.await`**. The compiler names it in the note.
1. **Drop the guard before awaiting**: compute under the lock, `drop(guard)` or scope it in `{ }`, then await. Prefer this - a `std::sync::Mutex` is the right choice when the lock is not held across await.
2. **`tokio::sync::Mutex`** only when the lock genuinely must be held across an await point.
3. **`Rc`/`RefCell` -> `Arc`/`tokio::sync`** when the value crosses a task boundary.
4. Check what is *implicitly* alive across the await - a temporary in a `match` scrutinee or a long expression lives to the end of the statement.

### Borrowing `self` in a stored future
An `async fn` that borrows `self` and whose future is stored produces a self-referential type. Take the data out by value or behind `Arc` before entering the async block, rather than boxing around the problem.

<!-- Rewritten for the shared workflow. The E-code playbook idea comes from udapy/rust-agentic-skills (MIT, (c) 2025-2026 Uday Phalak); see ../ATTRIBUTION-udapy-rust-agentic-skills.md -->
