# RTL kernels

A kernel can use hand-written RTL, or RTL edited after HLS, in place of the RTL that the HLS tool generates. Set `rtl_org` in `kernel.yaml` to point to that RTL. The HLS tool builds the port shell and RTL testbench; at the end of `hls`, Tessera replaces the generated RTL with `rtl_org`. The `rtl` step, the package, DC, GLS, and PrimePower then all use `rtl_org`.

The RTL must expose the exact ports of the HLS shell. [Catapult HLS](catapult_hls.md) gives the port rules and RTL templates for Catapult.

## Directory layout

Create a new pure-RTL kernel scaffold with `tessera new <kernel> <level> --rtl` (omits `impl/` and creates a starter `rtl/<kernel>.v`).

```text
kernels/<level>/<kernel>/
├── kernel.yaml             # sets rtl_org (and optional rtl_latency)
├── gen_samples.py          # input samples and golden reference outputs
├── <kernel>_tb.cpp         # standard testbench
├── rtl/
│   └── <kernel>.v          # hand-written or edited RTL (one or more .v/.sv files)
└── impl/
    └── <kernel>_impl.h     # optional: needed only for parent use, RAM ports, or edited RTL
```

`gen_samples.py` and `<kernel>_tb.cpp` follow [writing-kernels.md](../writing-kernels.md). Standard ANSI Verilog-2001 and SystemVerilog (`.v`/`.sv`) multi-file layouts are supported, with one module named `<kernel>`.

## `kernel.yaml` config

| Key | Description |
|---|---|
| `rtl_org` | Path, or list of paths, to `.v` or `.sv` files relative to the kernel folder. One module must match `<kernel>`. |
| `rtl_latency` | Optional integer (`>= 0`). Overrides `latency` in the packaged `manifest.yaml`. |

```yaml
rtl_org: rtl/l0_int_mul_rtl.v   # or [rtl/sub.v, rtl/top.v]
rtl_latency: 3                  # only when a parent blackboxes the kernel
```

## How it runs

By default, an `rtl_org` kernel needs **no** C++ implementation (`impl/<kernel>_impl.h` absent):

1. **Stub generation:** Tessera infers a C++ stub directly from `rtl_org`'s value and channel ports (RAM ports require `impl/<kernel>_impl.h`). A `clk` port selects a sequential shell; no `clk` port builds a combinational CCORE.
2. `cpp` **skipped,** `goldens.csv` **replayed:** Because the stub has no C++ math, `cpp` is skipped (`status.yaml` omits `cpp`, and `--to cpp` stops with an error). During RTL simulation, the stub replays `goldens.csv` so Questa compares `rtl_org` against the goldens (`rtl_org`'s output port order must match `goldens.csv`'s columns).
3. **Check, swap, and package (end of** `hls`**):**
   - Tessera checks `rtl_org`'s ports against the HLS shell (names, directions, widths); any mismatch fails `hls` with an error naming the port.
   - It swaps `rtl_org` into both the simulated RTL file and `concat_rtl.v`, keeping any library modules still instantiated by the outer shell or RTL.
   - It writes `package/` with `rtl_org` (and `rtl_latency` in `manifest.yaml` if set).
4. **Verification & backend:** `rtl` simulates `rtl_org` and passes only when simulation passes and `outputs_rtl.csv` matches `goldens.csv`. DC, GLS, and PrimePower run on the packaged `rtl_org`.

## Editing RTL after HLS

1. Run the kernel with `--to hls`.
2. Copy the generated RTL file from `build/` to `kernels/<level>/<kernel>/rtl/<kernel>_edited.v` (see [Catapult HLS](catapult_hls.md#get-the-shell-ports-or-rtl-to-edit) for exact paths).
3. Edit the copy directly.
4. Set `rtl_org: rtl/<kernel>_edited.v` in `kernel.yaml`.
5. Set `rtl_latency` if pipeline latency changed and a parent blackboxes the kernel.
6. Run from `hls` (`--from hls`) so Tessera swaps, packages, verifies in `rtl`, and synthesizes the edited RTL.

Keep `impl/<kernel>_impl.h` in place so the `cpp` test, shell generation, and any parents continue to use it.

## Blackboxing an RTL kernel

To call an **RTL (**`rtl_org`**) child** from a **C++ HLS parent**:

- **Give the RTL child a C++ model:** Add `impl/<child>_impl.h` so the HLS parent can run its `cpp` simulation.
- **Blackbox the child in the parent sweep:** List `<child>` in `flags.blackbox` (inlining fails because Catapult would synthesize the child's C++ instead of `rtl_org`).
- **Pass latency & area to the parent:** Set `rtl_latency` on the child if its latency differs from Catapult's C++ schedule, and set `flags.bb_syn_metrics: true` on the parent so DC uses the child's synthesized area.
