# Using Tessera

Use `tessera run` to build the designs in a sweep. You can stop at RTL verification, continue to synthesis and power analysis, or retry unfinished work.

After [setup](../README.md#install), run commands from the repository root. This example builds through RTL verification:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --to rtl
```

Each design gets a folder under `build/<kernel>/<hash>/`, with its RTL package, reports, and logs. Use [Analyze](analyze.md) to monitor progress and compare the available metrics:

```bash
tessera analyze l1_mod_add
```

Each run writes a log under `build/runs/`. The final summary reports a success count for each execution step. Individual tool logs are under `build/<kernel>/<hash>/logs/`.

Each run also writes a record, `build/runs/run_<timestamp>.json`, next to its log. Scripts and AI agents can read the run results from this JSON file, so they do not have to parse the log text. The record holds the command, the start and end times, and `ok`. For each kernel and step, it gives the number of designs that passed, failed, or were reused from an earlier run. For each failed design, it gives the step, the tool exit code, and the tool log path. The exit code and log path are `null` when the step failed without a tool error, for example after a Python exception. In that case, read the run log.

This example record is from a run where one design failed in the `hls` step, which also runs the RTL simulation:

```json
{
  "command": ["tessera", "run", "l1_mod_add", "-s", "sweeps/quick_start_l1_mod_add.yaml", "--to", "rtl"],
  "start": "2026-12-12T09:30:00",
  "end": "2026-12-12T09:41:12",
  "ok": false,
  "steps": [
    {"kernel": "l1_mod_add", "step": "gen", "passed": 3, "failed": 0, "reused": 0},
    {"kernel": "l1_mod_add", "step": "hls", "passed": 2, "failed": 1, "reused": 0}
  ],
  "failed": [
    {"kernel": "l1_mod_add", "design": "a5f2908658c5ca2d", "step": "hls",
     "exit_code": 1, "log": "build/l1_mod_add/a5f2908658c5ca2d/logs/catapult.tessera.log"}
  ]
}
```

## Select stages

After the RTL build, run logic synthesis to map the design to your ASIC cell library:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --only syn
```

Then verify the synthesized circuit and estimate power from its simulation activity:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --from gls --to pwr
```

`--to` includes the named stage. `--from` starts at the named stage and requires its earlier build files. `--only` selects one stage. Without these options, `frm` and `to` in `config.yaml` set the stage range.

![ASIC and FPGA stages and their tool groups](figures/run-stages.svg)

*Later stages use results from earlier stages. FPGA synthesis runs within Siemens Catapult.*

The stages are `gen → cpp → hls → rtl → syn → gls → pwr`:

| Stage | Purpose | Current tool integration |
|---|---|---|
| `gen` | Generate source wrappers, samples, and tool scripts. | Tessera |
| `cpp` | Compare C++ outputs with reference outputs. | Siemens Catapult |
| `hls` | Convert C++ to RTL through high-level synthesis. | Siemens Catapult |
| `rtl` | Verify the generated RTL with the testbench. | Siemens QuestaSim |
| `syn` | Map ASIC RTL to a cell library. | Synopsys DC |
| `gls` | Verify the synthesized circuit. | Siemens QuestaSim |
| `pwr` | Estimate power from simulation activity. | Synopsys PrimePower |

Siemens Catapult groups `cpp` and `hls` into one execution step. Use `--to cpp` for the C++ check alone. The `rtl` step runs the testbench makefile from `hls` in Siemens QuestaSim, without a Siemens Catapult license. To verify the RTL of an existing build again, use `--only rtl`. A parent with packaged children also needs the DesignWare simulation models from a Synopsys DC installation.

For FPGA sweeps, use `--to syn` from `gen`, `cpp`, or `hls`. AMD Vivado runs inside Siemens Catapult. The FPGA flow rejects standalone `--only syn`, `gls`, `pwr`, and `bb_syn_metrics: true`.

See `tessera run --help` for all options.

## Retry unfinished work

An interrupted run can leave some designs unfinished. To retry only the unfinished work, add `--resume`:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --to rtl --resume
```

Tessera records the result of each stage in `build/<kernel>/<hash>/status.yaml`. A stage is `true` (passed), `false` (failed), or absent (did not run):

| Stage | `true` when |
|---|---|
| `gen` | The design is fully generated. |
| `cpp` | The C++ simulation output is equal to the goldens. |
| `hls` | Siemens Catapult finished and wrote the package. |
| `rtl` | Siemens QuestaSim reports `Simulation PASSED`, and the RTL simulation output is equal to the goldens. |
| `syn` | Synopsys DC finished. |
| `gls` | The gate-level simulation passed. |
| `pwr` | Synopsys PrimePower finished. |

With `--resume`, Tessera skips a step when its stage is `true`. This applies to the requested kernel and its children. Before a step runs again, Tessera removes the old values of its stages.

The Siemens Catapult stages share one execution step, and `--resume` skips that step when `hls` is `true`. A successful `--to hls` run has no `rtl` value. To add RTL verification, use `--only rtl`.

Later steps use only the designs that passed `rtl`. Thus `syn` skips a design without `rtl: true`, and a parent links only children with `rtl: true`. `tessera pack` also requires `rtl: true`.

A build from before `status.yaml` has no recorded results. Thus `--resume` builds it again.

## Rebuild after changes

After changing source files, tool scripts, or library contents, rebuild from `gen` without `--resume`. This repeats the selected steps for the requested kernel. Child designs still reuse completed steps, so rebuild affected children as targets before their parents.

Source and tool changes do not affect the design hash. A rerun from `gen` moves previous design files into the design's `prior/` folder.

To change the design list in the sweep, start from `gen` again. Later-stage runs read the stored list in `build/<kernel>/flattened_sweep_config.json`, along with flags from the current sweep file.

## Control parallelism

Use a thread budget to limit how many tool jobs run at once:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --to rtl -t 8 -p 2
```

`-t` sets the total thread budget. `-p` sets threads per process for tools that support them. Here, those tools get at most four concurrent jobs. Siemens Catapult uses one thread per job, so it can run up to eight jobs. Available tool licenses can reduce these counts.

The thread defaults and memory threshold are in [config.yaml.tmpl](../config.yaml.tmpl).
