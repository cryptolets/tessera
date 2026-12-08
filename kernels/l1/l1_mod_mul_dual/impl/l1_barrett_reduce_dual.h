#ifndef _L1_BARRETT_REDUCE_DUAL_H_
#define _L1_BARRETT_REDUCE_DUAL_H_

#include <ac_int.h>
#include "params.h"
#include "field_list.h"
#include "l0_int_mul_impl.h"
#include "l1_mul_par.h"
#include "l0_int_cmul_impl.h"

// Barrett reduction, t mod q, for the field curve_sel picks.
// A fixed constant has one cmul per field.
template<class _FIELDS>
class l1_barrett_reduce_dual {
    using F0 = field_at<_FIELDS, 0>;
    using F1 = field_at<_FIELDS, 1>;
    static constexpr int W = _FIELDS::W;

    l0_int_mul_impl<W>  mul_q_inst;
    l1_mul_par<2*W>     mul_red_inst;
    l0_int_cmul_impl<2*W, typename F0::MU, CMUL_OUTPUT_HI>   cmul_mu0_inst;
    l0_int_cmul_impl<2*W, typename F1::MU, CMUL_OUTPUT_HI>   cmul_mu1_inst;
    l0_int_cmul_impl<W,   typename F0::Q,  CMUL_OUTPUT_FULL> cmul_q0_inst;
    l0_int_cmul_impl<W,   typename F1::Q,  CMUL_OUTPUT_FULL> cmul_q1_inst;

public:
    void run(
        const ac_int<1, false> curve_sel,
        const ac_int<2*W, false> t,
        const ac_int<W, false> q,
        const ac_int<2*W, false> mu,
        ac_int<W, false> &z
    ) {
        // m = (t * mu) >> 2W, which is below 2^W
        ac_int<W, false> m_red;
        if constexpr (RC_TYPE == FIXED_RC) {
            ac_int<W+1, false> m0, m1;
            cmul_mu0_inst.run(t, m0);
            cmul_mu1_inst.run(t, m1);
            m_red = (curve_sel ? m1 : m0).template slc<W>(0);
        } else {
            ac_int<4*W, false> m;
            mul_red_inst.run(t, mu, m);
            m_red = m.template slc<W>(2*W);
        }

        // m * q
        ac_int<2*W, false> mq;
        if constexpr (Q_TYPE == FIXED_Q) {
            ac_int<2*W, false> mq0, mq1;
            cmul_q0_inst.run(m_red, mq0);
            cmul_q1_inst.run(m_red, mq1);
            mq = curve_sel ? mq1 : mq0;
        } else {
            mul_q_inst.run(m_red, q, mq);
        }

        // t - m*q, which is below 3q
        ac_int<2*W+1, true> t_mq = t - mq;
        ac_int<W+2, false> diff = t_mq.template slc<W+2>(0);

        // z = diff - 2q, diff - q or diff, whichever first lands below q
        ac_int<W+2, true> path1 = diff - 2*q;
        ac_int<W+1, true> path2 = diff - q;
        z = (!path1[W+1]) ? (ac_int<W, false>)path1 :
            (!path2[W])   ? (ac_int<W, false>)path2 :
                            (ac_int<W, false>)diff;
    }
};

#endif /* _L1_BARRETT_REDUCE_DUAL_H_ */
