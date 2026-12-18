proc run_osci_test {test test_cpp_only design_build_dir} {
    # SCVerify writes the RTL sim makefile at extract, which the rtl step runs
    flow package require /SCVerify

    # run c++ tests with osci
    if {$test} {
        puts "Running C++ tests with osci"
        set sample_fp [file join $design_build_dir test samples.csv]
        set output_fp [file join $design_build_dir test outputs_cpp.csv]
        set golden_fp [file join $design_build_dir test goldens.csv]

        flow package option set /SCVerify/INVOKE_ARGS "$sample_fp $output_fp"
        flow run /SCVerify/launch_make ./scverify/Verify_orig_cxx_osci.mk {} SIMTOOL=osci sim

        # check if golden and output match
        set diff_result [catch {exec diff -q $golden_fp $output_fp} diff_output]
        if {$diff_result != 0} {
            puts "ERROR: Verifying C++ with osci"
            puts "  diff output: $diff_output"
            exit 1
        } else {
            puts "PASS: Output matches golden"
        }
    }

    # If test_cpp_only is true, exit after testing C++ code with osci
    if {$test_cpp_only} {
        puts "Exiting after testing C++ code only"
        exit 0
    }
}
