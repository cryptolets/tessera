# Functional Verification

Tessera checks functional behavior before HLS, after RTL generation, and after ASIC synthesis. Each kernel supplies a Python generator for test inputs and reference outputs, plus a C++ testbench that calls the design. C++ and RTL checks compare outputs with those reference results. Gate-level simulation reuses the testbench to check the synthesized circuit. These checks use simulation, not formal verification.

## Verification setup for a kernel

The kernel's `gen_samples.py` generates inputs for the selected design parameters and computes expected outputs through the [reference library](../reference/). These expected outputs are called **goldens**. The generator defines which inputs and edge cases the checks cover.

The kernel's C++ testbench reads each input row, calls the design, and returns its outputs. It must read the input columns in the order the generator writes them. Its returned outputs must match the golden columns in order and representation. If the design uses a different representation, the testbench converts inputs before the call and converts outputs back for comparison.

Tessera runs the generator during the `gen` stage. It writes the inputs and goldens under `build/<kernel>/<hash>/test/`. Verification then adds the output files:

| File | Contents |
|---|---|
| `samples.csv` | Test inputs, one case per row. |
| `goldens.csv` | Expected outputs for each input row. |
| `outputs_cpp.csv` | Outputs from C++ verification. |
| `outputs_rtl.csv` | Outputs from RTL verification. |

For a new kernel, [Writing Kernels](writing-kernels.md#add-samples-and-a-testbench) shows how to implement the generator and testbench. Existing kernels already provide this setup.

## Streaming and stateful kernels

The `run_tb` testbench function makes a new design for each sample row. Thus it cannot test a kernel that keeps state between calls, or a kernel that reads N inputs and writes M outputs. Use `run_tb_stream` for these kernels. [Writing Kernels](writing-kernels.md#write-a-streaming-or-stateful-kernel) explains these kernels.

### Sample format

Column 0 of each row in `samples.csv` and `goldens.csv` is a test id. The rows of one test are next to each other. A test can have a different number of input rows and golden rows. This example is for a kernel that writes one sum for each 2 inputs:

```text
samples.csv       goldens.csv
i0,i1             o0,o1
0,10              0,30
0,20              0,70
0,30              1,11
0,40
1,5
1,6
```

`run_tb_stream` reads the rows of one test and removes the test id. It gives these rows to your function in one call. Your function returns the output rows of that test. `run_tb_stream` puts the test id in front of each output row and writes the rows to the output file.

### Testbench

Declare the design and its channels as `static`. They then stay the same for all tests, as the one RTL design does. This example writes all input rows of a test to the input channel. Then it calls the design until the input channel is empty:

```cpp
csv_t run_per_test(csv_t& rows) {
  static ac_channel<ac_int<BITWIDTH, false> > x;
  static ac_channel<ac_int<BITWIDTH + 3, false> > z;
  static CCS_DESIGN(l1_demo_sum_top) dut;

  for (auto &r : rows) x.write(parse_ac_int<BITWIDTH>(r[0]));
  while (x.available(1)) dut.run(x, z);

  csv_t out;
  while (z.available(1)) out.push_back({z.read().to_string(AC_DEC)});
  return out;
}

CCS_MAIN(int argc, char** argv) {
  run_tb_stream(run_per_test, argv[1], argv[2]); // samples_file, output_file
  CCS_RETURN(0);
}
```

The design gets one reset at the start of the RTL simulation. It does not get a reset between tests. Thus the kernel must clear its own state at the end of each test.

## C++ verification

C++ verification checks the configured implementation before RTL generation. After [setup](../README.md#install), run this command from the repository root:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --to cpp
```

This generates the test inputs and goldens, then runs the C++ testbench through Siemens Catapult and OSCI. Tessera compares `outputs_cpp.csv` with `goldens.csv`. If the files differ, the check fails. The command stops before RTL generation and requires a Siemens Catapult license.

## RTL verification

RTL verification checks the hardware produced by high-level synthesis. After the C++ check passes, generate and verify the RTL:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --to rtl
```

Siemens Catapult generates the RTL and connects it to the kernel's testbench through SCVerify, its verification flow. The `rtl` step then runs the simulation in Siemens QuestaSim. The step passes only when QuestaSim reports `Simulation PASSED` and `outputs_rtl.csv` is equal to `goldens.csv`.

## Gate-level simulation (GLS)

Gate-level simulation checks the circuit after logic synthesis maps it to ASIC cells. It requires an existing RTL verification build and the netlist from Synopsys DC. [Using Tessera](usage.md#select-stages) explains how to produce that netlist.

After those stages complete, run GLS with the same sweep:

```bash
tessera run l1_mod_add -s sweeps/quick_start_l1_mod_add.yaml --only gls
```

Tessera substitutes the gate netlist for the RTL in the Siemens Catapult SCVerify testbench. Siemens QuestaSim simulates it with the cell library's simulation models. SCVerify performs the comparison, and Tessera records its pass or fail result from the simulation log.

## Test case coverage

A passing check covers the generated samples for the designs that ran. It does not prove correctness for every input or every sweep combination.

`flags.num_test_samples` controls the requested count. Individual generators add fixed edge cases or exclude unsupported inputs, so the actual row count can differ. The kernel's `gen_samples.py` defines those cases.

[Sweeps](sweeps.md) shows how to set the sample count. After a count change, start the run from `gen` to regenerate the CSV files.

## Investigate a mismatch

Locate the failed design in the run summary. Paths in this section are relative to `build/<kernel>/<hash>/`.

For C++ or RTL failures, open `logs/catapult.tessera.log`. For gate-level failures, open `logs/gls.tessera.log`.

For a C++ or RTL mismatch, enter that design directory. Compare the expected and actual CSV files:

```bash
diff -u test/goldens.csv test/outputs_cpp.csv
diff -u test/goldens.csv test/outputs_rtl.csv
```

Use the command for the failed stage. The header occupies line 1, so the first sample occupies line 2 in each file.

For a mismatch on line 2, inspect the corresponding input row:

```bash
sed -n '2p' test/samples.csv
```

Verify the input column order, output widths, signedness, and representation conversions against the kernel README and testbench. For gate-level failures, read the SCVerify diagnostics in the gate-level log.

If an output file is missing, inspect the tool log first. [Using Tessera](usage.md) lists the run and tool log locations.
