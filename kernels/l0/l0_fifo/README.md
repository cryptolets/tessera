# `l0_fifo` - First-In, First-Out Queue

## Description

A queue of `DEPTH` words of `BITWIDTH` bits. It is a ring buffer on its own array `mem`, with head, tail and count registers.

A parent keeps `l0_fifo_impl<DEPTH, BITWIDTH>` as a class member and calls these functions:

| function | does |
|----------|------|
| `push(data)` | Adds `data` at the tail. A push to a full queue is ignored. |
| `pop(data)` | Gives the word at the head and removes it. Returns `false` when the queue is empty. |
| `full()`, `empty()` | Give the state of the queue. |
| `run(push, wdata, pop, rdata, valid, full, empty)` | At most one push and one pop. The standalone design and its testbench use it. |

The ports of `run`:

| port | direction | width |
|------|-----------|-------|
| `push` | in | 1 |
| `wdata` | in | `BITWIDTH` |
| `pop` | in | 1 |
| `rdata` | out | `BITWIDTH` |
| `valid` | out | 1 |
| `full` | out | 1 |
| `empty` | out | 1 |

`run` accepts the push and the pop on the queue from before the call:

| Queue before the call | Push and pop in one call |
|---|---|
| Empty | Only the push. The word stays for a later pop, and `valid` is 0. |
| Partly full | Both. `rdata` is the oldest word, the new word goes at the tail, and the count does not change. |
| Full | Only the pop. The new word is discarded. |

`valid` is 1 only for an accepted pop. When `valid` is 0, `rdata` is 0. `full` and `empty` give the state after the call.

Direct calls to `push` and `pop` take effect in call order. Thus on an empty queue, `push` then `pop` gives the new word, but `pop` then `push` gives no word.

The storage is the array `mem`. With `impl` `rf2p` (the default), `2p`, `dp` or `ff`, a push and a pop fit in one cycle (`ii: 1`). These types have a separate read port and write port, or use flip-flops.

Sweep design parameters:

- `depth` — the number of words. It does not have to be a power of 2.
- `bitwidth` — the width of a word
- `period` — the target clock period, in ns
- `tech_type` — the target technology node
- `ii` — the initiation interval

The `kernel.yaml` sets `words: depth`, `bits: bitwidth` and `ignore_precedences: [rw]` for `mem`. Change its options under `sweep.memories.l0_fifo.mem`, for example `impl: [rf2p, 2p]`. [Memories](../../../docs/memories.md) gives the options.

## Test Sample Generation Strategy

The design keeps its state from one test to the next, so the samples use the stream format. One row is one `run` call. Each call gives one golden row: `rdata`, `valid`, `full` and `empty`. A Python model in `gen_samples.py` gives the goldens.

The tests push words and pop them in the same order, and push and pop in one call. They fill the queue to full, push when it is full, and push and pop in one call when it is full. Then they drain it to empty, pop when it is empty, and push and pop in one call when it is empty. One test makes the head and the tail wrap around several times. A last test does random pushes and pops.

## HLS RTL Generation and Simulation

Verifies the C++, generates the RTL with HLS, then verifies the RTL with the same testbench.

```
python -m tessera run l0_fifo -s sweeps/l0_fifo.yaml --to rtl
```

## Running Logic Synthesis

Synthesizes the generated RTL to a gate netlist and reports its area, delay and power estimate.

```
python -m tessera run l0_fifo -s sweeps/l0_fifo.yaml --only syn
```
