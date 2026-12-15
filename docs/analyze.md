# Analyze & Monitor

Use `tessera analyze` to compare design parameters with area, timing, and power metrics. During a run, the same command shows available results and the last completed step for each packaged design. This guide shows how to monitor progress, compare candidates, and select designs for synthesis.

## See the results

After the [quick start](../README.md#quick-start), run this command from the repository root:

```bash
tessera analyze l1_mod_add
```

The table has one row per package in `build/l1_mod_add/`. Each row combines the design's parameters with its available metrics. After RTL generation, the table shows Siemens Catapult estimates. Synopsys DC synthesis and Synopsys PrimePower results appear after those stages run.

## Monitor a run

In another terminal, rerun the same command to see new results. To refresh the table every five seconds, use `watch`:

```bash
watch -n 5 tessera analyze l1_mod_add
```

The `done` column shows the last completed execution step. The `rtl` and `gls` columns show whether the RTL simulation and the gate-level simulation passed (`P`) or failed (`F`). Designs appear only after their packages exist, so the table does not list every queued or active design. For current tool activity, use the run and tool logs described in [Using Tessera](usage.md).

## Filter and export

To compare only designs with a 1 ns period and II of 1, apply both filters:

```bash
tessera analyze l1_mod_add -w period=1.0 -w ii=1
```

Use column names in filters. Repeat `-w` to require several matches. To export the same selection for a spreadsheet or plotting tool:

```bash
tessera analyze l1_mod_add -w period=1.0 -w ii=1 --csv results.csv
```

To read the same selection from a script, print it as JSON:

```bash
tessera analyze l1_mod_add -w period=1.0 --json
```

Each JSON row has the table columns, the design hash (`design`), and the steps that the design completed (`steps_done`). Only the JSON goes to standard output. Logs go to standard error.

To show only the designs that passed RTL simulation and synthesis, give the stages:

```bash
tessera analyze l1_mod_add --passed rtl,syn
```

A design must pass every stage in the list. You can use `--passed` with `-w`, `--pareto`, and `--best`. For example, to get the Pareto frontier of only the synthesized designs at 1.0 ns:

```bash
tessera analyze l1_mod_add -w period=1.0 --passed syn --pareto
```

For other display and build-directory options, see `tessera analyze --help`.

## Pick the best design

Use `--best` to get one design for each `kernel_key` group: the correct design with the smallest value of a metric. For example, to get the smallest design, and the fastest of the designs within 3% of that area:

```bash
tessera analyze l1_mod_add --best area --tie 3% --then latency
```

A design is correct when no stage failed, the RTL simulation passed, and the design met timing. Thus `--best` never picks a design built only `--to hls`. The metric can be `area`, `latency`, `power`, or a metric column such as `luts`. Measured values from synthesis or power analysis apply when they are available, as for `--pareto`.

| Option | Effect |
|---|---|
| `--tie PERCENT` | Designs within `PERCENT` of the best value count as equal. The default is an exact match. |
| `--then METRIC` | Of the equal designs, the design with the smallest `METRIC` wins. The lowest design hash wins a tie that remains. |

`--tie` and `--then` work only with `--best`. If a group has no correct design, a warning says `no correct design`. If no correct design has the metric, the warning says `no correct design has <metric>`.

## Select designs for synthesis

ASIC synthesis can take longer than HLS. Pareto selection uses Siemens Catapult area and latency estimates to choose candidates before Synopsys DC runs. It helps explore the tradeoff between smaller hardware and faster results.

For the quick-start sweep with RTL packages, change `syn_sel` under `flags` in `sweeps/quick_start_l1_mod_add.yaml`:

```yaml
flags:
  syn_sel: pareto
```

Then run synthesis with that sweep and compare the results:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --only syn
tessera analyze l1_mod_add
```

Tessera compares designs within the arithmetic groups defined by `kernel_key` in each kernel's `kernel.yaml`. Use one technology per sweep for comparable area estimates. The selector orders candidates by area and retains each design whose latency matches or improves the best latency so far. Equal-latency candidates can remain. Latency is cycles times period for sequential designs, or delay for combinational designs.

To synthesize only the smallest and fastest candidates, use `syn_sel: small_fast`. To synthesize every design, use `syn_sel: all`. These choices control synthesis selection. The analysis table still shows all available packages, including those without synthesis results.

[Sweeps](sweeps.md) explains how to configure the designs and other run flags.

## Where the results come from

Each build stage records its metrics in `build/<kernel>/<hash>/package/manifest.yaml`. The analyzer combines these metrics with parameters from `design.yaml` and stage results from `status.yaml`. A blank metric means no result is available. A build from before `status.yaml` shows blank `done`, `rtl` and `gls` columns.

The manifest also describes the RTL module, ports, and child designs. See [Packaging](packaging.md#what-is-inside) for the package contents. Two manifest fields help assess synthesis results beyond the table: `met_dc` records the design's timing and design-check verdict, and `met_all` includes its children. Each verdict is `true`, `false`, or `null`. A completed synthesis step alone does not mean the design met its constraints.

The [analyzer](../tessera/analyze.py) defines the displayed metrics and unit conversions.
