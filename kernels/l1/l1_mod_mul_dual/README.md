# `l1_mod_mul_dual` - Dual-Field Modular Multiplication

## Description
This kernel does a modular multiplication, `z = x * y mod q`, in one of two prime fields. The 1-bit input `curve_sel` selects the field at run time: `0` selects `FIELDS[0]` and `1` selects `FIELDS[1]`. The sweep key `fields` gives the two fields, for example `[pallas_base, vesta_base]`. The two fields must have the same width `W`.

The two fields share as much hardware as possible:

- One `l0_int_mul` calculates `t = x * y` for both fields.
- One add/sub datapath does the reduction for both fields.
- A fixed constant (`q`, `q'` or `mu`) has one `l0_int_cmul` for each field. The two cmuls operate in parallel, and `curve_sel` selects one output.
- A variable constant is an input port. The caller supplies the value of the active field, so the kernel adds no multiplier and no mux for it.

The arithmetic is the same as in [`l1_mod_mul`](../l1_mod_mul/README.md). `mred` selects Montgomery or Barrett reduction. `q_type` and `rc_type` select a fixed constant or an input port.

| port | direction | width |
|------|-----------|-------|
| `curve_sel` | in | 1 |
| `x`  | in        | `FIELDS::W` |
| `y`  | in        | `FIELDS::W` |
| `q`  | in        | `FIELDS::W`, only with `var_q` |
| `rc` | in        | `FIELDS::W` (Montgomery) or `2 * FIELDS::W` (Barrett), only with `var_rc` |
| `z`  | out       | `FIELDS::W` |

With `var_q` or `var_rc`, the caller must supply `q` or `rc` of the field that `curve_sel` selects. The kernel does not do a check of this value.

Sweep design parameters:

- `bitwidth` — the width of the field elements. The sweep must give it, and `fields` sets it to the widest field.
- `fields` — the two prime fields, in `curve_sel` order, for example `[[pallas_base, vesta_base]]`. Only named fields of equal width are permitted.
- `mred` — the reduction algorithm: `mred_mont` or `mred_bar`
- `q_type` — `fixed_q` or `var_q`
- `rc_type` — `fixed_rc` or `var_rc`
- `mul_type` — the multiplier structure: `mul_nor`, `mul_sb` or `mul_kar`
- `base_mul_width` — the operand width at which the recursion stops and a native multiplier is used
- `kar_base_mul_width` — the operand width at which Karatsuba changes to schoolbook
- `period` — the target clock period, in ns
- `tech_type` — the target technology node or FPGA part
- `ii` — the initiation interval, the number of cycles between two accepted inputs
- `dep_period_ratio` — the clock period of a blackboxed child, as a ratio of `period`
- `dep_io_ratio` — the part of the period of a blackboxed child that the parent keeps for its logic at each port

### Montgomery Reduction

The kernel uses `R = 2^W` for both fields. Thus the Montgomery domain is the same for the two fields when they have the same width. The reduction calculates `m = (t mod R) * q' mod R` and `u = (t + m * q) / R`. Then one conditional subtraction of `q` gives the result. With `fixed_rc`, `q'` of each field has its own `l0_int_cmul`, and `curve_sel` selects the `m` value.

### Barrett Reduction

The reduction calculates `m = floor(t * mu / 2^(2W))` and `z = t - m * q`. Then up to two conditional subtractions of `q` give the result. With `var_rc`, the kernel uses `l1_mul_par` from `l1_mod_mul`. It calculates only the high half of `t * mu` with three partial products. Catapult makes a parallel copy of the blackboxed multiplier for each call, so `ii: 1` is possible.

### Fixed constants on a multi-field design

A design with `fields` has no single `FIELD`. Thus the top wrapper removes each fixed port and gives the value zero to the implementation. The implementation does not read the `q` or `rc` port in fixed mode. It uses the constants of the two fields and selects them with `curve_sel`. This includes the `q` of the final subtraction.

## Code Layout

The code has the same layout as `l1_mod_mul`:

- `impl/l1_mod_mul_dual_impl.h` — the top. It calculates the shared `t = x * y` and sends `t` to one of the two reduction classes.
- `impl/l1_mont_reduce_dual.h` — Montgomery reduction for the two fields.
- `impl/l1_barrett_reduce_dual.h` — Barrett reduction for the two fields. With `var_rc`, it uses `l1_mul_par` from `l1_mod_mul/impl/`.

## Dependencies

- `l0_int_mul` with `bitwidth = W` — the product `x * y`, shared by both fields. With `var_q`, a second one calculates `m * q`. With `var_rc`, one more calculates the product by `rc`. For Barrett, `l1_mul_par` calls it three times, once for each partial product.
- `l0_int_cmul` with `bitwidth = W` or `2W` — two for each fixed constant, one for each field: `q` with `fixed_q`, and `q'` or `mu` with `fixed_rc`.

## Test Sample Generation Strategy

The samples are 50% for `FIELDS[0]` and 50% for `FIELDS[1]`. Every operand is less than the `q` of its field. Each sample row has the columns `curve_sel, x, y, q, rc`. The `q` and `rc` columns hold the values of the active field. A fixed design does not read them.

| Category | Coverage | Share |
| --- | --- | ---: |
| Boundary and identity edges | `0`, `1`, `q-1`, the midpoint, powers of two and `x * x^-1 = 1`. The fields alternate. | 10% |
| `curve_sel` stress | The bursts `0,1,0,1` and `0,0,1,1` back to back | 5% |
| Sub-bitwidth random | The width of `x` is spread over `1..W`. `y` has a random width. `curve_sel` is random. | 60% |
| Full-width random | Both `x` and `y` in `[q/2, q-1]` | 25% |

The edge cases come first, in a fixed order. When the edge share is larger than the fixed list, random pairs of edge values fill it. The golden output is `x * y mod q` on plain operands, from the reference library. For Montgomery designs, the testbench moves the operands into and out of the Montgomery domain.

A wrong per-field constant can cause errors on only some of the vectors. Use 100 samples or more.

## HLS RTL Generation and Simulation

This command does a C++ check, makes the RTL with HLS, and then does an RTL check with the same testbench.

```
python -m tessera run l1_mod_mul_dual -s sweeps/l1_mod_mul_dual.yaml --to rtl
```

## Running Logic Synthesis

This command synthesizes the RTL to a gate netlist and reports the area, the delay and an estimate of the power.

```
python -m tessera run l1_mod_mul_dual -s sweeps/l1_mod_mul_dual.yaml --to syn
```

## Authors

Gaurav Kuwar

## References

[1] Peter L. Montgomery. 1985. Modular Multiplication Without Trial Division. Mathematics of Computation 44, 170, 519–521.

[2] Paul Barrett. 1986. Implementing the Rivest Shamir and Adleman Public Key Encryption Algorithm on a Standard Digital Signal Processor. In Advances in Cryptology, CRYPTO '86.
