#include "l0_fifo_top.h"
#include "tb_helper.h"

// One row is one run call: push, wdata, pop. Each call gives one output row:
// rdata, valid, full, empty.
csv_t run_per_test(csv_t& rows) {
  static CCS_DESIGN(l0_fifo_top) dut;

  csv_t out;
  for (auto &r : rows) {
    ac_int<BITWIDTH, false> rdata = 0;
    bool valid, full, empty;
    dut.run(r[0] == "1", parse_ac_int<BITWIDTH>(r[1]), r[2] == "1", rdata, valid, full, empty);
    out.push_back({rdata.to_string(AC_DEC), to_string(valid), to_string(full), to_string(empty)});
  }
  return out;
}

// required for sc verify flow in Catapult
CCS_MAIN(int argc, char** argv) {
  run_tb_stream(run_per_test, argv[1], argv[2]); // samples_file, output_file
  CCS_RETURN(0);
}
