# `l2_point_add_rcb_dual` - Dual-Curve Point Addition (Short Weierstrass, Complete)

## Description
This kernel adds two points on one of two short Weierstrass curves with $a = 0$, $y^2 = x^3 + b$. The 1-bit input `curve_sel` selects the curve at run time: `0` selects `FIELDS[0]` and `1` selects `FIELDS[1]`. The sweep key `fields` gives the base fields of the two curves, for example `[pallas_base, vesta_base]`. The two fields must have the same width `W`.

The kernel uses Algorithm 7 of Renes, Costello and Batina [1]. This formula is complete. It adds two points, doubles a point and adds the point at infinity with the same steps, so the hardware has no branch. The points are in homogeneous projective coordinates $(X : Y : Z)$, which represent the affine point $(X/Z, Y/Z)$. The point at infinity is $(0 : Y : 0)$ with $Y \neq 0$.

The two curves share one datapath:

- One `l1_mod_mul_dual` does all 14 products: 12 products of two variables and 2 products by $b_3 = 3b$.
- One `l1_mod_add` and one `l1_mod_sub` do the 19 additions and subtractions. Their `q` input is the `q` of the active field.
- The kernel selects the constants of the active curve once, at the start: `q` with `fixed_q`, and $b_3$. Montgomery designs use `b3_mont` and Barrett designs use `b3`.

Catapult makes parallel copies of each shared child, so `ii: 1` is possible.

| port | direction | width |
|------|-----------|-------|
| `curve_sel` | in | 1 |
| `P0` | in        | `PointProj`, three `FIELDS::W` coordinates |
| `P1` | in        | `PointProj`, three `FIELDS::W` coordinates |
| `q`  | in        | `FIELDS::W`, only with `var_q` |
| `rc` | in        | `FIELDS::W` (Montgomery) or `2 * FIELDS::W` (Barrett), only with `var_rc` |
| `R`  | out       | `PointProj`, three `FIELDS::W` coordinates |

With `var_q` or `var_rc`, the caller must supply `q` or `rc` of the curve that `curve_sel` selects. The kernel does not do a check of this value. $b_3$ is always a constant of the two curves. The kernel has no `coef_type`.

Sweep design parameters:

- `bitwidth` — the width of the field elements. The sweep must give it, and `fields` sets it to the widest field.
- `fields` — the base fields of the two curves, in `curve_sel` order, for example `[[pallas_base, vesta_base]]`. Both curves must have $a = 0$ and fields of equal width. Tessera does not do a check of $a$ for this kernel.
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

### Fixed constants on a multi-field design

A design with `fields` has no single `FIELD`. Thus the top wrapper removes each fixed port and gives the value zero to the implementation. The implementation does not read the `q` or `rc` port in fixed mode. It selects the constants of the active curve with `curve_sel`.

### Montgomery domain

All points are in the Montgomery domain with `R = 2^W`. `R` is the same for the two fields, because they have the same width. `b3_mont` is different for each field, because it is `3b * R mod q`.

## Code Layout

- `impl/l2_point_add_rcb_dual_impl.h` — the top. It selects the constants of the active curve and does Algorithm 7 with the shared children.

## Dependencies

- `l1_mod_mul_dual` with parameters `fields`, `mred` — every product, for both curves
- `l1_mod_add` with parameter `field = FIELDS[0]` — the sums. `q` is a port, so the one `W`-bit adder serves both fields.
- `l1_mod_sub` with parameter `field = FIELDS[0]` — the differences. `q` is a port, as for `l1_mod_add`.
- `l0_int_mul` and `l0_int_cmul` — through `l1_mod_mul_dual`
- `l0_int_add` and `l0_int_sub` — through `l1_mod_add` and `l1_mod_sub`

## Test Sample Generation Strategy

The samples are 50% for `FIELDS[0]` and 50% for `FIELDS[1]`. Every input point lies on its curve, or is the point at infinity. Each sample row has the columns `curve_sel, X0, Y0, Z0, X1, Y1, Z1, q, rc`. The `q` and `rc` columns hold the values of the active curve. A fixed design does not read them.

| Category | Coverage | Share |
| --- | --- | ---: |
| Infinity and completeness | `O+O`, `O+P`, `P+O` and `P+(-P)`, with `O = (0, Y, 0)` and `Y != 0`. The first `O+O` uses `Y = 1` and `Y = q-1`. | 10% |
| Boundary `Z` | `Z` in `{1, 2, q-1}` | 5% |
| `curve_sel` stress | The bursts `0,1,0,1` and `0,0,1,1` back to back | 5% |
| Doubling and projective equivalence | `P + P` with the same `Z`, and `P + λP` with a different `Z` | 20% |
| Random distinct `P + Q` | Random points, random `Z` and random `curve_sel` | 60% |

The rows come in the order of the table. The deterministic edge cases come first. Each random point uses either square root as `y`. Each projective input has its own random `Z`, so the kernel cannot rely on `Z = 1`.

The golden output is the affine sum, which the reference library calculates with the group law. Each golden row has the columns `x, y, inf`. For the point at infinity, the row is `0, 0, 1`. The testbench changes the result to this form to compare it. If the result has `Z = 0` but is not `(0 : Y : 0)` with `Y != 0`, the testbench writes `invalid`, and the compare fails. For Montgomery designs, the testbench moves each coordinate into and out of the Montgomery domain.

A wrong per-curve constant can cause errors on only some of the vectors. Use 100 samples or more.

## HLS RTL Generation and Simulation

This command does a C++ check, makes the RTL with HLS, and then does an RTL check with the same testbench.

```
python -m tessera run l2_point_add_rcb_dual -s sweeps/l2_point_add_rcb_dual.yaml --to rtl
```

## Running Logic Synthesis

This command synthesizes the RTL to a gate netlist and reports the area, the delay and an estimate of the power.

```
python -m tessera run l2_point_add_rcb_dual -s sweeps/l2_point_add_rcb_dual.yaml --to syn
```

## Authors

Gaurav Kuwar

## References

[1] Joost Renes, Craig Costello, and Lejla Batina. 2016. Complete addition formulas for prime order elliptic curves. Cryptology ePrint Archive, Paper 2015/1060. https://eprint.iacr.org/2015/1060
