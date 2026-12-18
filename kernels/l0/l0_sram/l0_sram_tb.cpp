#include "l0_sram_top.h"
#include "tb_helper.h"

typedef ac_int<ac::nbits<WORDS - 1>::val, false> addr_t;

// One row is one run call: re, raddr, we, waddr, wdata. A call that reads gives one output row.
csv_t run_per_test(csv_t& rows) {
  static CCS_DESIGN(l0_sram_top) dut;

  csv_t out;
  for (auto &r : rows) {
    bool re = r[0] == "1";
    bool we = r[2] == "1";
    ac_int<BITWIDTH, false> rdata = 0;
    dut.run(re, parse_ac_int<addr_t::width>(r[1]), rdata,
            we, parse_ac_int<addr_t::width>(r[3]), parse_ac_int<BITWIDTH>(r[4]));
    if (re) out.push_back({rdata.to_string(AC_DEC)});
  }
  return out;
}

// required for sc verify flow in Catapult
CCS_MAIN(int argc, char** argv) {
  run_tb_stream(run_per_test, argv[1], argv[2]); // samples_file, output_file
  CCS_RETURN(0);
}
