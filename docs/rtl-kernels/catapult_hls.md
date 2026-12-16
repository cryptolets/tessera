# RTL kernels for Catapult HLS

Because Tessera swaps `rtl_org` directly into Catapult's generated SCVerify testbench and package shell, your top module must match the exact port names and handshake protocol Catapult expects. See [RTL kernels](README.md) for directory layout, `kernel.yaml` keys, and workflow.

## Get the shell ports or RTL to edit

Catapult writes the kernel module on its own (without `ccs_*`/`mgc_*` library cells or outer combinational wrappers) to `rtl.v`:

- **Sequential:** `build/<kernel>/<hash>/Catapult/<kernel>.v1/rtl.v`
- **Combinational:** `build/<kernel>/<hash>/Catapult/td_ccore_solutions/<kernel>_*/rtl.v`

1. Run the kernel with `--to hls`.
2. Open that `rtl.v` file: copy the `module <kernel>` port header for hand-written RTL, or copy the whole file to `kernels/<level>/<kernel>/rtl/<kernel>_edited.v` when editing HLS RTL directly.

In stub-only mode, Tessera builds the shell from the ports of `rtl_org`. Then the check compares the names that Catapult writes with your names.

## Port rules

Use this table to name your top module's Verilog ports so they match Catapult's shell 1-to-1 (and so Tessera can infer the C++ stub automatically when `impl/<kernel>_impl.h` is absent). Any mismatch in port name, direction, or width fails `hls` before simulation.

| C++ argument | Sequential shell ports | Combinational CCORE ports |
|---|---|---|
| None | `clk`, `rst` (synchronous, active high) | None |
| Input value `x`, `W` bits | `input [W-1:0] x_rsc_dat`, `output x_triosy_lz` | `input [W-1:0] x` |
| Output value `z`, `W` bits | `output [W-1:0] z_rsc_dat`, `output z_triosy_lz` | `output [W-1:0] z` |
| Input channel `x` | `input [W-1:0] x_rsc_dat`, `input x_rsc_vld`, `output x_rsc_rdy` | Not possible |
| Output channel `z` | `output [W-1:0] z_rsc_dat`, `output z_rsc_vld`, `input z_rsc_rdy` | Not possible |
| Array `a[M]` of `W` bits | One packed bus: `a[i]` is at bits `[W*i+W-1 : W*i]` | Same |

Notes:

- Data ports use `x_rsc_dat`, while `triosy` ports use `x_triosy_lz` (no `_rsc_`). The port check matches the exact shell names.
- Channel ports have no `triosy` port.
- Multi-file RTL (`rtl_org: [rtl/sub.v, rtl/top.v]`), standard ANSI Verilog-2001 headers, `output reg`, and `.sv` files are supported; the module matching `<kernel>` must declare all shell ports.
- RAM ports (`_adr`, `_we`, `_d`, `_q`) require `impl/<kernel>_impl.h` so Catapult builds the RAM shell.

## Triosy timing

In Catapult, **triosy** (**Tr**ansaction **I/O** **Sy**nc, named `<port>_triosy_lz`, active-high 1-bit output from your module) is the handshake used on sequential scalar and packed-array ports. Because those ports carry only raw data wires (no `valid`/`ready`), the SCVerify testbench relies on `triosy` pulses to know when to feed inputs and sample outputs:

- **Input `<in>_triosy_lz = 1`:** tells the testbench *"I consumed this input on this clock edge — advance to the next sample."*
- **Output `<out>_triosy_lz = 1`:** tells the testbench *"My output is valid on this clock edge — sample `<out>_rsc_dat` and check it against the golden value."*

For an `II=1` kernel with fixed latency `L`, the output `triosy` is the input `triosy` delayed by `L-1` cycles:

```text
cycle:           0     1     2     3
x_rsc_dat:       in0   in1   in2   ...
x_triosy_lz:     1     1     1     ...
z_rsc_dat (L=3): X     X     out0  out1
z_triosy_lz:     0     0     1     1     <-- delayed by L-1 = 2 cycles (SCVerify checks out0 here)
```

For non-`II=1` or stalled scalar kernels, assert `x_triosy_lz` only on cycles when a new input is consumed and `z_triosy_lz` on the cycle the matching output is valid. A pulse one cycle early or late fails the `rtl` step.

## Templates

### Pipelined value kernel (latency 3)

```verilog
module l0_int_mul_rtl (
    input clk, rst,
    input  [63:0]  x_rsc_dat, output x_triosy_lz,
    input  [63:0]  y_rsc_dat, output y_triosy_lz,
    output [127:0] z_rsc_dat, output z_triosy_lz
);
    reg [127:0] p0, p1, p2;
    always @(posedge clk) begin
        p0 <= x_rsc_dat * y_rsc_dat;
        p1 <= p0;
        p2 <= p1;
    end
    assign z_rsc_dat = p2;

    // Input triosy: every cycle after reset. Output triosy: L-1 = 2 cycles later.
    assign x_triosy_lz = ~rst;
    assign y_triosy_lz = ~rst;
    reg [1:0] d;
    always @(posedge clk) d <= rst ? 2'b0 : {d[0], 1'b1};
    assign z_triosy_lz = d[1];
endmodule
```

Set `rtl_latency: 3` in `kernel.yaml` if a parent uses this kernel.

### Combinational kernel

```verilog
module l0_add_rtl (
    input  [63:0] x, y,
    output [64:0] z
);
    assign z = x + y;
endmodule
```

A combinational `rtl_org` has no `clk`, no `rst`, and no `triosy` ports. Catapult wraps combinational CCOREs in an outer clocked wrapper automatically. Set `rtl_latency: 0` if a parent uses this kernel.

### Channel FIFO with stalls

```verilog
module l0_fifo_rtl (
    input clk, rst,
    input  [31:0] x_rsc_dat, input  x_rsc_vld, output x_rsc_rdy,
    output [31:0] z_rsc_dat, output z_rsc_vld, input  z_rsc_rdy
);
    reg [31:0] mem [0:3];
    reg [1:0] wp, rp;
    reg [2:0] n;
    wire push = x_rsc_vld && x_rsc_rdy;
    wire pop  = z_rsc_vld && z_rsc_rdy;
    assign x_rsc_rdy = n != 4;
    assign z_rsc_vld = n != 0;
    assign z_rsc_dat = mem[rp];
    always @(posedge clk)
        if (rst) begin
            wp <= 0; rp <= 0; n <= 0;
        end else begin
            if (push) begin mem[wp] <= x_rsc_dat; wp <= wp + 1; end
            if (pop) rp <= rp + 1;
            n <= n + push - pop;
        end
endmodule
```

A channel kernel does not need `rtl_latency`, because a parent cannot blackbox it.

## Pipelined stub

Catapult only pipelines a stub-only sequential shell to the sweep's `II` if `kernel.yaml` calls `set_ii` (without it, the stub defaults to non-pipelined and SCVerify prints a harmless throughput warning):

```yaml
states:
  compile: |
    set_ii
```

Without it, SCVerify gives a throughput warning. The warning does not cause a failure.

## Problems and causes

| Symptom | Cause |
|---|---|
| `hls` fails with `rtl_org port <name> ...` | A name, direction, or width is not the same as in the shell. Compare with Catapult's `rtl.v`. |
| `rtl` fails with `Incorrect Data Detected` | The data is wrong, or the output `triosy` comes at the wrong cycle. |
| `rtl` fails with `Specified maximum simulation time reached` | An output `triosy` or `vld` never comes. The simulation stops after 10000 cycles per sample. |
| `Latency: N cycles does not match expected M cycles` | A warning only. The `rtl` step result does not use it. |
| `cannot blackbox '<kernel>': its rtl_org has no C++ model` | Add `impl/<kernel>_impl.h`. |
| `<parent> inlines '<kernel>', which has rtl_org` | Add the kernel to `flags.blackbox` of the parent. |
