#ifndef _L0_INT_SUB_MW_H_
#define _L0_INT_SUB_MW_H_

#include <ac_int.h>
#include "word_helper.h"

// https://cacr.uwaterloo.ca/hac/about/chap14.pdf
// 14.9 Algorithm Multiple-precision subtraction
// Note: words N = n+1, _WORD_WIDTH = log2(b)
template<int _BITWIDTH, int _WORD_WIDTH>
ac_int<_BITWIDTH+1, true> l0_int_sub_mw(
    const ac_int<_BITWIDTH, false> x,
    const ac_int<_BITWIDTH, false> y
) {
    using wd = words<_BITWIDTH, _WORD_WIDTH>;
    ac_int<wd::PAD, false> xp = x, yp = y;

    ac_int<wd::PAD+1, false> w = 0;
    ac_int<1, false> c = 0; // c <- 0

    for (int i = 0; i < wd::N; i++) {
        // 2.1 w_i <- (x_i - y_i - c) mod b
        ac_int<_WORD_WIDTH+1, true> w_i_ext = xp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH)
                                            - yp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH) - c;
        w.set_slc(i*_WORD_WIDTH, w_i_ext.template slc<_WORD_WIDTH>(0));

        // 2.2 If (x_i - y_i - c) >= 0 then c <- 0; otherwise c <- 1
        c = w_i_ext[_WORD_WIDTH];
    }

    // The final borrow is the sign, and x - y fits in the low n+1 bits
    w[wd::PAD] = c;
    return w.template slc<_BITWIDTH+1>(0); // 3.
}

#endif /* _L0_INT_SUB_MW_H_ */
