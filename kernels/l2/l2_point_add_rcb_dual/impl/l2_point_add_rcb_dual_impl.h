#ifndef _L2_POINT_ADD_RCB_DUAL_H_
#define _L2_POINT_ADD_RCB_DUAL_H_

#include <ac_int.h>
#include "params.h"
#include "field_list.h"
#include "ec_helper.h"
#include "l1_mod_mul_dual_impl.h"
#include "l1_mod_add_impl.h"
#include "l1_mod_sub_impl.h"

// Complete projective addition for a = 0, Algorithm 7 of eprint 2015/1060,
// on one of two curves, picked by curve_sel at run time. Both curves share
// one datapath: 14 dual modmuls (12 M + 2 m3b) and 19 adds/subs.
template<class _FIELDS, int _MRED>
class l2_point_add_rcb_dual_impl {
    using F0 = field_at<_FIELDS, 0>;
    using F1 = field_at<_FIELDS, 1>;

    l1_mod_mul_dual_impl<_FIELDS, _MRED> modmul_inst;
    // The add/sub take q as a port, so one W-bit unit serves both fields
    l1_mod_add_impl<F0>                  modadd_inst;
    l1_mod_sub_impl<F0>                  modsub_inst;

    typedef ac_int<_FIELDS::W, false> fe;

public:
    void run(
        const ac_int<1, false> curve_sel,
        const PointProj<_FIELDS> P0,
        const PointProj<_FIELDS> P1,
        const ac_int<_FIELDS::W, false> q,
        const ac_int<l1_mod_mul_dual_consts<_FIELDS, _MRED>::RC, false> rc,
        PointProj<_FIELDS> &R
    ) {
        // A multi-field top passes a fixed q as zero, so pick the field's q here
        fe q_s = q;
        if constexpr (Q_TYPE == FIXED_Q) {
            q_s = curve_sel ? F1::Q::VALUE() : F0::Q::VALUE();
        }
        // b3 = 3b of the active curve, in the domain of the reduction
        fe b3;
        if constexpr (_MRED == MRED_MONT) {
            b3 = curve_sel ? F1::B3_MONT::VALUE() : F0::B3_MONT::VALUE();
        } else {
            b3 = curve_sel ? F1::B3::VALUE() : F0::B3::VALUE();
        }

        fe t0, t1, t2, t3, t4, t5, t6, t7;
        modmul_inst.run(curve_sel, P0.X, P1.X, q_s, rc, t0);  // t0 = X1*X2
        modmul_inst.run(curve_sel, P0.Y, P1.Y, q_s, rc, t1);  // t1 = Y1*Y2
        modmul_inst.run(curve_sel, P0.Z, P1.Z, q_s, rc, t2);  // t2 = Z1*Z2
        modadd_inst.run(P0.X, P0.Y, q_s, t3);                 // t3 = X1+Y1
        modadd_inst.run(P1.X, P1.Y, q_s, t4);                 // t4 = X2+Y2
        modmul_inst.run(curve_sel, t3, t4, q_s, rc, t5);      // t5 = t3*t4
        modadd_inst.run(t0, t1, q_s, t6);                     // t6 = t0+t1
        modsub_inst.run(t5, t6, q_s, t7);                     // t7 = t5-t6

        fe t8, t9, t10, t11, t12;
        modadd_inst.run(P0.Y, P0.Z, q_s, t8);                 // t8 = Y1+Z1
        modadd_inst.run(P1.Y, P1.Z, q_s, t9);                 // t9 = Y2+Z2
        modmul_inst.run(curve_sel, t8, t9, q_s, rc, t10);     // t10 = t8*t9
        modadd_inst.run(t1, t2, q_s, t11);                    // t11 = t1+t2
        modsub_inst.run(t10, t11, q_s, t12);                  // t12 = t10-t11

        fe t13, t14, t15, t16, t17;
        modadd_inst.run(P0.X, P0.Z, q_s, t13);                // t13 = X1+Z1
        modadd_inst.run(P1.X, P1.Z, q_s, t14);                // t14 = X2+Z2
        modmul_inst.run(curve_sel, t13, t14, q_s, rc, t15);   // t15 = t13*t14
        modadd_inst.run(t0, t2, q_s, t16);                    // t16 = t0+t2
        modsub_inst.run(t15, t16, q_s, t17);                  // t17 = t15-t16

        fe t18, t19, t20, t21, t22, t23;
        modadd_inst.run(t0, t0, q_s, t18);                    // t18 = t0+t0
        modadd_inst.run(t18, t0, q_s, t19);                   // t19 = t18+t0
        modmul_inst.run(curve_sel, t2, b3, q_s, rc, t20);     // t20 = b3*t2
        modadd_inst.run(t1, t20, q_s, t21);                   // t21 = t1+t20
        modsub_inst.run(t1, t20, q_s, t22);                   // t22 = t1-t20
        modmul_inst.run(curve_sel, t17, b3, q_s, rc, t23);    // t23 = b3*t17

        fe t24, t25, t26, t27, t28, t29;
        modmul_inst.run(curve_sel, t12, t23, q_s, rc, t24);   // t24 = t12*t23
        modmul_inst.run(curve_sel, t7, t22, q_s, rc, t25);    // t25 = t7*t22
        modsub_inst.run(t25, t24, q_s, R.X);                  // X3 = t25-t24
        modmul_inst.run(curve_sel, t23, t19, q_s, rc, t26);   // t26 = t23*t19
        modmul_inst.run(curve_sel, t22, t21, q_s, rc, t27);   // t27 = t22*t21
        modadd_inst.run(t27, t26, q_s, R.Y);                  // Y3 = t27+t26
        modmul_inst.run(curve_sel, t19, t7, q_s, rc, t28);    // t28 = t19*t7
        modmul_inst.run(curve_sel, t21, t12, q_s, rc, t29);   // t29 = t21*t12
        modadd_inst.run(t29, t28, q_s, R.Z);                  // Z3 = t29+t28
    }
};

#endif /* _L2_POINT_ADD_RCB_DUAL_H_ */
