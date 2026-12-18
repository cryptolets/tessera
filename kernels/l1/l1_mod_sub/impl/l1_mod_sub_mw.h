#ifndef _L1_MOD_SUB_MW_H_
#define _L1_MOD_SUB_MW_H_

#include <ac_int.h>
#include "word_helper.h"

// Word-serial a - b mod q, with the subtract and the add of
// HAC 14.9 and 14.7 in one loop, so their word steps overlap
template<int _BITWIDTH, int _WORD_WIDTH>
ac_int<_BITWIDTH, false> l1_mod_sub_mw(
    const ac_int<_BITWIDTH, false> a,
    const ac_int<_BITWIDTH, false> b,
    const ac_int<_BITWIDTH, false> q
) {
    using wd = words<_BITWIDTH, _WORD_WIDTH>;
    ac_int<wd::PAD, false> ap = a, bp = b, qp = q;

    ac_int<wd::PAD, false> diff;
    ac_int<1, false> c_0 = 0;

    ac_int<wd::PAD, false> adder_out;
    ac_int<1, false> c_1 = 0;

    for (int i = 0; i < wd::N; i++) {
        // 1. diff = a - b
        ac_int<_WORD_WIDTH+1, true> w_i_ext_0 = ap.template slc<_WORD_WIDTH>(i*_WORD_WIDTH)
                                              - bp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH) - c_0;
        diff.set_slc(i*_WORD_WIDTH, w_i_ext_0.template slc<_WORD_WIDTH>(0));
        c_0 = w_i_ext_0[_WORD_WIDTH];

        // 2. adder_out = diff + q
        ac_int<_WORD_WIDTH+1, false> w_i_ext_1 = diff.template slc<_WORD_WIDTH>(i*_WORD_WIDTH)
                                               + qp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH) + c_1;
        adder_out.set_slc(i*_WORD_WIDTH, w_i_ext_1.template slc<_WORD_WIDTH>(0));
        c_1 = w_i_ext_1[_WORD_WIDTH];
    }

    // 3. diff if a >= b, else adder_out
    ac_int<wd::PAD, false> result;
    for (int i = 0; i < wd::N; i++) {
        ac_int<_WORD_WIDTH, false> diff_w = diff.template slc<_WORD_WIDTH>(i*_WORD_WIDTH);
        ac_int<_WORD_WIDTH, false> adder_out_w = adder_out.template slc<_WORD_WIDTH>(i*_WORD_WIDTH);
        ac_int<_WORD_WIDTH, false> r_w = !c_0 ? diff_w : adder_out_w;
        result.set_slc(i*_WORD_WIDTH, r_w);
    }

    return result.template slc<_BITWIDTH>(0);
}

#endif /* _L1_MOD_SUB_MW_H_ */
