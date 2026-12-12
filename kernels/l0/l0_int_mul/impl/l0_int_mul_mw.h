#ifndef _L0_INT_MUL_MW_H_
#define _L0_INT_MUL_MW_H_

#include <ac_int.h>
#include "word_helper.h"

// https://cacr.uwaterloo.ca/hac/about/chap14.pdf
// 14.12 Algorithm Multiple-precision multiplication
// Note: words N = n+1, _WORD_WIDTH = log2(b)
// word_mul multiplies two words, so one multiplier serves every step
template<int _BW_X, int _BW_Y, int _WORD_WIDTH, class _WORD_MUL>
ac_int<_BW_X+_BW_Y, false> l0_int_mul_mw(
    const ac_int<_BW_X, false> x,
    const ac_int<_BW_Y, false> y,
    _WORD_MUL &word_mul
) {
    using wx = words<_BW_X, _WORD_WIDTH>;
    using wy = words<_BW_Y, _WORD_WIDTH>;
    ac_int<wx::PAD, false> xp = x;
    ac_int<wy::PAD, false> yp = y;

    ac_int<wx::PAD+wy::PAD, false> w = 0; // 1. zero out

    // 2.
    for (int i = 0; i < wy::N; i++) {
        ac_int<_WORD_WIDTH, false> c = 0; // c <- 0
        for (int j = 0; j < wx::N; j++) {
            ac_int<2*_WORD_WIDTH, false> prod;
            word_mul.run(xp.template slc<_WORD_WIDTH>(j*_WORD_WIDTH),
                         yp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH), prod); // x_j * y_i
            ac_int<_WORD_WIDTH, false> w_i_j = w.template slc<_WORD_WIDTH>((i+j)*_WORD_WIDTH); // w_(i+j)
            ac_int<2*_WORD_WIDTH, false> uv = w_i_j + prod + c; // (uv)_b = w_(i+j) + x_j*y_i + c
            w.set_slc((i+j)*_WORD_WIDTH, uv.template slc<_WORD_WIDTH>(0)); // w_(i+j) <- v
            c = uv.template slc<_WORD_WIDTH>(_WORD_WIDTH); // c <- u
        }
        w.set_slc((i+wx::N)*_WORD_WIDTH, c); // w_(i+n+1) <- u
    }

    return w.template slc<_BW_X+_BW_Y>(0); // 3.
}

#endif /* _L0_INT_MUL_MW_H_ */
