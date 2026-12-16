# `l0_sram` - On-Chip Memory

## Description

A memory of `WORDS` words of `BITWIDTH` bits. Tessera maps it to the SRAM macros of the technology, or to flip-flops, as the `memories` options select. [Memories](../../../docs/memories.md) gives the options.

A parent keeps `l0_sram_impl<WORDS, BITWIDTH>` as a class member and calls these functions:

| function | does |
|----------|------|
| `read(addr)` | Gives the word at `addr`. |
| `write(addr, data)` | Writes `data` at `addr`. |
| `run(re, raddr, rdata, we, waddr, wdata)` | At most one read and one write. The standalone design and its testbench use it. |

The ports of `run`:

| port | direction | width |
|------|-----------|-------|
| `re` | in | 1 |
| `raddr` | in | `ceil(log2(WORDS))` |
| `rdata` | out | `BITWIDTH` |
| `we` | in | 1 |
| `waddr` | in | `ceil(log2(WORDS))` |
| `wdata` | in | `BITWIDTH` |

When the read and the write of one call use the same address, the read gives the new data (write-first). A bypass in `l0_sram` gives this value, so the result does not depend on the macro. The result is the same for each `impl` and each `ii`. `rdata` is 0 when `re` is 0.

Only `run()` provides the bypass. If you call `read()` and `write()` directly, use different addresses for accesses in the same cycle.

The storage is one C++ array, `mem`. Its word must fit in one macro of the SRAM package.

Sweep design parameters:

- `words` — the number of words
- `bitwidth` — the width of a word
- `period` — the target clock period, in ns
- `tech_type` — the target technology node
- `ii` — the initiation interval. With `impl` `2p`, `rf2p`, `dp` or `ff`, `ii: 1` is possible. With `impl` `sp`, `rfsp`, `hdsp` or `sram`, `ii` must be 2 or more.

The `kernel.yaml` sets `words: words`, `bits: bitwidth` and `ignore_precedences: [rw]` for `mem`. Change its options under `sweep.memories.l0_sram.mem`, for example `impl: [sp, rf2p]`.

## Test Sample Generation Strategy

Each row in the sample stream represents one `run()` call. The memory retains its contents across tests. The Python model in [gen_samples.py](gen_samples.py) records one expected result per read.

| Test ID | Scenario | What the test checks |
| --- | --- | --- |
| 0 | Write and read back | The first eight words (or the whole array if smaller) retain their values. |
| 1 | Read and write in one call | Each write updates the next address in the sequence. A final read checks the write to address 0. |
| 2 | First and last addresses | Zeros, all ones, and a byte pattern expose incorrect overwrites and byte swaps. |
| 3 | Read and write the same address | The read returns the new value, even on consecutive calls or the first access to an unused address. |
| 4 | Random accesses | Random reads and writes match the model over `num_test_samples` calls. |

Every read targets an address that the same call or an earlier call wrote. For random calls with both operations, the generator forces a shared address with 25% probability.

## HLS RTL Generation and Simulation

Verifies the C++, generates the RTL with HLS, then verifies the RTL with the same testbench.

```
python -m tessera run l0_sram -s sweeps/l0_sram.yaml --to rtl
```

## Running Logic Synthesis

Synthesizes the generated RTL to a gate netlist and reports its area, delay and power estimate.

```
python -m tessera run l0_sram -s sweeps/l0_sram.yaml --only syn
```
