#ifndef _L1_MONT_REDUCE_DUAL_H_
#define _L1_MONT_REDUCE_DUAL_H_

#include <ac_int.h>
#include "params.h"
#include "field_list.h"
#include "l0_int_mul_impl.h"
#include "l0_int_cmul_impl.h"

// Montgomery reduction, t * R^-1 mod q, for the field curve_sel picks.
// Both fields use R = 2^W. A fixed constant has one cmul per field.
template<class _FIELDS>
class l1_mont_reduce_dual {
    using F0 = field_at<_FIELDS, 0>;
    using F1 = field_at<_FIELDS, 1>;
    static constexpr int W = _FIELDS::W;

    l0_int_mul_impl<W>                mul_q_inst;
    l0_int_mul_impl<W, MUL_OUTPUT_LO> mul_lo_inst;
    l0_int_cmul_impl<W, typename F0::Q_PRIME, CMUL_OUTPUT_LO>   cmul_q_prime0_inst;
    l0_int_cmul_impl<W, typename F1::Q_PRIME, CMUL_OUTPUT_LO>   cmul_q_prime1_inst;
    l0_int_cmul_impl<W, typename F0::Q,       CMUL_OUTPUT_FULL> cmul_q0_inst;
    l0_int_cmul_impl<W, typename F1::Q,       CMUL_OUTPUT_FULL> cmul_q1_inst;

public:
    void run(
        const ac_int<1, false> curve_sel,
        const ac_int<2*W, false> t,
        const ac_int<W, false> q,
        const ac_int<W, false> q_prime,
        ac_int<W, false> &z
    ) {
        // m = (t mod R) * q_prime mod R
        ac_int<W, false> t_red = t.template slc<W>(0);
        ac_int<W, false> m_red;
        if constexpr (RC_TYPE == FIXED_RC) {
            ac_int<W, false> m0, m1;
            cmul_q_prime0_inst.run(t_red, m0);
            cmul_q_prime1_inst.run(t_red, m1);
            m_red = curve_sel ? m1 : m0;
        } else {
            ac_int<2*W, false> m;
            mul_lo_inst.run(t_red, q_prime, m);  // only the low half is read
            m_red = m.template slc<W>(0);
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

        // u = (t + m*q) / R, which is below 2q
        ac_int<2*W+1, false> t_mq = t + mq;
        ac_int<W+1, false> u = t_mq >> W;

        // z = u >= q ? u - q : u
        ac_int<W+2, true> diff = u - q;
        z = (!diff[W+1]) ? (ac_int<W, false>)diff : (ac_int<W, false>)u;
    }
};

#endif /* _L1_MONT_REDUCE_DUAL_H_ */
