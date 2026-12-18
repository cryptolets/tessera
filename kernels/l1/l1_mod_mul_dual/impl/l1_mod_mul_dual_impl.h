#ifndef _L1_MOD_MUL_DUAL_H_
#define _L1_MOD_MUL_DUAL_H_

#include <ac_int.h>
#include "params.h"
#include "field_list.h"
#include "l0_int_mul_impl.h"
#include "l1_mont_reduce_dual.h"
#include "l1_barrett_reduce_dual.h"

template<class _FIELDS, int _MRED>
struct l1_mod_mul_dual_consts {
    // Montgomery reduces by q_prime, Barrett by the wider mu
    static constexpr int RC = (_MRED == MRED_BAR) ? 2*_FIELDS::W : _FIELDS::W;
};

// x * y mod q for one of two fields, picked by curve_sel at run time.
// Both fields share the x * y multiplier and the reduction add/sub.
template<class _FIELDS, int _MRED>
class l1_mod_mul_dual_impl {
    l0_int_mul_impl<_FIELDS::W>       int_mul_inst;
    l1_mont_reduce_dual<_FIELDS>      mont_inst;
    l1_barrett_reduce_dual<_FIELDS>   barrett_inst;

public:
    void run(
        const ac_int<1, false> curve_sel,
        const ac_int<_FIELDS::W, false> x,
        const ac_int<_FIELDS::W, false> y,
        const ac_int<_FIELDS::W, false> q,
        const ac_int<l1_mod_mul_dual_consts<_FIELDS, _MRED>::RC, false> rc,
        ac_int<_FIELDS::W, false> &z
    ) {
        // A multi-field top passes a fixed q as zero, so resolve it once here
        ac_int<_FIELDS::W, false> q_s = q;
        if constexpr (Q_TYPE == FIXED_Q) {
            q_s = curve_sel ? field_at<_FIELDS, 1>::Q::VALUE()
                            : field_at<_FIELDS, 0>::Q::VALUE();
        }

        // t = x * y, shared by both fields
        ac_int<2*_FIELDS::W, false> t;
        int_mul_inst.run(x, y, t);

        if constexpr (_MRED == MRED_MONT) {
            mont_inst.run(curve_sel, t, q_s, rc, z);
        } else {
            barrett_inst.run(curve_sel, t, q_s, rc, z);
        }
    }
};

#endif /* _L1_MOD_MUL_DUAL_H_ */
