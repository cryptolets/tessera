# On-Chip Memories

ASIC kernels can map large C++ arrays to foundry SRAM macros. Rather than hardcoding vendor macro names in kernel source, you describe each array's size and port needs in `kernel.yaml`, and Tessera selects matching macros from the target technology's SRAM package across HLS, simulation, synthesis, GLS, and PrimePower.

## Declaring memories

Add each array under `memories` in `kernel.yaml` using its C++ array name (a kernel can declare multiple memories):

```yaml
memories:
  twiddles:
    words: 256
    bits: 64
    impl: rfsp
  poly_buf:
    words: 4096
    bits: 64
    banks: 4
```

Any kernel that declares `memories` is sequential (`force_combinational` is not allowed). blackboxing child kernels that use SRAM macros is not supported.

### Configuration fields

Each entry under `memories` describes one array. Both `words` and `bits` accept a positive integer or a design parameter name.

| Field | Default | Meaning |
| --- | --- | --- |
| `words` | Required | Number of elements in the array. |
| `bits` | Required | Width of each element in bits. |
| `read_ports`, `write_ports` | `1` each | Number of read and write ports the array needs. See [Macro types](#macro-types) for limits on simultaneous access. |
| `banks` | `1` | Number of banks that store the array. |
| `bank_mode` | `depth` | `depth` groups consecutive addresses in each bank. `interleave` spreads adjacent addresses across banks for parallel access. |
| `impl` | `sram` | Use `sram` for any compatible SRAM macro or specify a type from the table below. Use `ff` for flip-flops or `catapult` to let HLS choose. |
| `ignore_precedences` | `[]` | Access orders that HLS can relax. See [Memory precedences](#memory-precedences-ignore_precedences). |

### Macro types

The SRAM macro type determines which accesses can occur in the same clock cycle.

| Macro type | Ports | Accesses in one cycle |
| --- | --- | --- |
| `sp` | One shared port | One read or one write |
| `rfsp` | One shared port | One read or one write |
| `hdsp` | One shared port | One read or one write |
| `2p` | One read port, one write port | One read and one write |
| `rf2p` | One read port, one write port | One read and one write |
| `dp` | Two shared ports | Two reads, two writes, or one of each |

Tessera counts a single shared port as both a read port and a write port. The default port counts therefore allow single-port macros. If your loop must read and write in the same cycle, set `impl` to `2p`, `rf2p`, or `dp`.

### Memory precedences (`ignore_precedences`)

At `II=1`, a new loop iteration starts every cycle, even if the previous iteration has not finished. If HLS cannot rule out a conflict between memory accesses, it can delay the next iteration.

Use `ignore_precedences` only when a change in access order cannot change the result. For `impl: ff`, Tessera ignores this setting.

- `rw` — read then write
- `wr` — write then read
- `ww` — write then write

Both built-in kernels use `ignore_precedences: [rw]` and preserve write-to-read order across calls.

- [`l0_sram`](../kernels/l0/l0_sram/README.md) — If `run()` reads and writes the same address, a bypass returns the new data directly.
- [`l0_fifo`](../kernels/l0/l0_fifo/README.md) — `run()` accepts both a push and a pop only when the queue is neither empty nor full. In that case, the read and the write use different addresses.

## Memory sweeps

### Varying array sizes

You can vary the length of `twiddles` across designs without changing the C++ code. In this example, `poly_buf` stays at 4096 words.

**`kernel.yaml`** — Set `words: depth` so the sweep controls the length of `twiddles`. Include `depth` in `design_key` so each length gets a separate build.

```yaml
design_key: [depth, bitwidth, tech_type, period, io_delay, ii]
memories:
  twiddles: {words: depth, bits: bitwidth, impl: rfsp}
  poly_buf: {words: 4096, bits: bitwidth, banks: 4}
```

**Sweep YAML** — Try two lengths and keep both arrays at 64 bits per word. The declarations in `kernel.yaml` already refer to `depth` and `bitwidth`, so the sweep can set them directly. Use [`sweep.memories`](#overriding-settings-for-one-array) only to override a field on a specific array.

```yaml
sweep:
  depth: [256, 512]
  bitwidth: [64]
  tech_type: [gf12_highperf]
  period: [1.0]
  ii: [1]

flags:
  syn_sel: all
```

**C++** — Use the sizes from `params.h`. Tessera sets `TWIDDLES_WORDS` to 256 in one design and 512 in the other.

```cpp
#include "params.h"

typedef ac_int<POLY_BUF_BITS, false> word_t;

void run(...) {
    ac_int<TWIDDLES_BITS, false> twiddles[TWIDDLES_WORDS];
    word_t poly_buf[POLY_BUF_WORDS];
    ...
}
```

For other arrays, use the uppercase array name followed by `_WORDS` or `_BITS`. Replace each group of `.` or `:` characters with `_`.

### Overriding settings for one array

Use `sweep.memories.<kernel>.<array>` in the [sweep YAML](sweeps.md) to override fields from `kernel.yaml`. This example compares two SRAM types and two bank counts for `poly_buf`.

```yaml
sweep:
  memories:
    my_kernel:
      poly_buf:
        impl: [sp, rfsp]
        banks: [1, 4]
```

The four combinations produce four designs.

## How Tessera selects macros

For each SRAM memory (`impl` other than `ff` or `catapult`), Tessera picks the macro with the smallest total tiled area from those meeting all criteria:

- Matches the requested `impl` macro type (or any type when `impl: sram`).
- Provides enough ports (`interleave` banking distributes port demand across banks).
- Has macro word width `>= bits` so each array word maps to one macro word.
- Fits the bank depth: `depth` banking tiles across multiple macros when needed, while `interleave` requires each bank to fit within a single macro's depth.
- Meets the target clock period (`min_period_ns <= period`).

## Using Tessera memory primitives (`l0_sram` & `l0_fifo`)

Declare each memory as a class member in the parent kernel. In the parent's `kernel.yaml`, match `words` and `bits` to the C++ dimensions.

### Basic SRAM

Include `"l0_sram_impl.h"` and declare a buffer of 256 words, each 64 bits wide.

```cpp
l0_sram_impl<256, 64> buf;
```

```yaml
memories:
  buf.mem: {words: 256, bits: 64, impl: rf2p, ignore_precedences: [rw]}
```

For distinct addresses, the parent can call `read()` and `write()` directly.

```cpp
rdata = buf.read(raddr);
buf.write(waddr, wdata);
```

If the addresses can match, use [`run()`](../kernels/l0/l0_sram/README.md) instead. With both enables set, a read at the write address returns `wdata`.

```cpp
buf.run(re, raddr, rdata, we, waddr, wdata);
```

### Banked SRAM

Keep the same `buf` declaration. For parallel reads, choose a layout that places the two addresses in different banks.

| Two banks, 256 words | Bank 0 | Bank 1 |
| --- | --- | --- |
| `depth` | Addresses 0–127 | Addresses 128–255 |
| `interleave` | Even addresses | Odd addresses |

For two adjacent reads, use interleaved banks and request two read ports.

```yaml
memories:
  buf.mem: {words: 256, bits: 64, impl: rf2p, banks: 2, bank_mode: interleave, read_ports: 2}
```

```cpp
auto even = buf.read(2 * i);
auto odd  = buf.read(2 * i + 1);
```

For `i` from 0 to 127, these reads target different banks. Check the HLS schedule to see whether they run in parallel.

### Wide-word SRAM

If one word exceeds the macro width, split it into smaller parts (limbs). For a 256-bit word, use two 128-bit SRAMs at the same address.

```cpp
l0_sram_impl<256, 128> lo, hi;
```

```yaml
memories:
  lo.mem: {words: 256, bits: 128, impl: rf2p}
  hi.mem: {words: 256, bits: 128, impl: rf2p}
```

Here `wdata` and `rdata` are both `ac_int<256, false>`. Each write splits the word. Each read combines the two limbs.

```cpp
if (we) {
    lo.write(addr, wdata.slc<128>(0));
    hi.write(addr, wdata.slc<128>(128));
} else {
    rdata.set_slc(0, lo.read(addr));
    rdata.set_slc(128, hi.read(addr));
}
```

### FIFO storage

For a [FIFO](../kernels/l0/l0_fifo/README.md), include `"l0_fifo_impl.h"` and declare a member such as `l0_fifo_impl<16, 64> rxq;`. Its storage is `rxq.mem`.

```yaml
memories:
  rxq.mem: {words: 16, bits: 64, impl: rf2p, ignore_precedences: [rw]}
```

For either primitive, use the same array name under `sweep.memories.<parent>` to [override its settings](#overriding-settings-for-one-array).
