#include "l2_point_add_rcb_dual_top.h"
#include "tb_helper.h"
#include "ec_helper.h"

#if MRED == MRED_BAR
static constexpr int RC_W = 2*BITWIDTH;
#else
static constexpr int RC_W = BITWIDTH;
#endif

vector<string> run_per_row(vector<string>& samples_row) {
  ac_int<1, false> curve_sel = parse_ac_int<1>(samples_row[0]);
  PointProj<FIELDS> P0, P1;
  P0.X = parse_ac_int<BITWIDTH>(samples_row[1]);
  P0.Y = parse_ac_int<BITWIDTH>(samples_row[2]);
  P0.Z = parse_ac_int<BITWIDTH>(samples_row[3]);
  P1.X = parse_ac_int<BITWIDTH>(samples_row[4]);
  P1.Y = parse_ac_int<BITWIDTH>(samples_row[5]);
  P1.Z = parse_ac_int<BITWIDTH>(samples_row[6]);
  // q and rc of the active curve
  ac_int<BITWIDTH, false> q = parse_ac_int<BITWIDTH>(samples_row[7]);
  ac_int<RC_W, false> rc = parse_ac_int<RC_W>(samples_row[8]);

#if MRED == MRED_MONT
  P0 = to_mont<FIELDS>(P0, q);
  P1 = to_mont<FIELDS>(P1, q);
#endif

  PointProj<FIELDS> R;
  CCS_DESIGN(l2_point_add_rcb_dual_top) dut;

  // q and rc are ports only when they are variable
  dut.run(curve_sel, P0, P1,
#if Q_TYPE != FIXED_Q
          q,
#endif
#if RC_TYPE != FIXED_RC
          rc,
#endif
          R);

#if MRED == MRED_MONT
  R = from_mont<FIELDS>(R, q);
#endif

  // The output is compared as the affine point, plus a flag for infinity.
  // Infinity must come out as (0 : Y : 0) with Y != 0; any other Z = 0
  // output is not a point, so it is marked to fail the compare.
  if (R.Z == 0) {
    bool valid = R.X == 0 && R.Y != 0;
    return {"0", "0", valid ? "1" : "invalid"};
  }
  PointAff<FIELDS> A = proj_to_aff<FIELDS>(R, q);
  return {A.x.to_string(AC_DEC), A.y.to_string(AC_DEC), "0"};
}

// required for sc verify flow in Catapult
CCS_MAIN(int argc, char** argv) {
  run_tb(run_per_row, argv[1], argv[2]); // samples_file, output_file
  CCS_RETURN(0);
}
