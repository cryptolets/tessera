#ifndef _L1_MOD_MUL_MW_H_
#define _L1_MOD_MUL_MW_H_

#include <ac_int.h>
#include "word_helper.h"
#include "l0_int_mul_mw.h"

// https://cacr.uwaterloo.ca/hac/about/chap14.pdf
// 14.36 Algorithm Montgomery multiplication, x*y*R^-1 mod q with R = 2^n
// Note: words N = n+1, _WORD_WIDTH = log2(b), q = m
// Note: using full-width addition for simplicity, but word-width muls
// A padded top word is a shorter digit, so the shifts add up to n and R
// matches the full-width design. q_prime is -q^-1 mod 2^n, so its low
// bits are m' = -q^-1 mod b.
template<int _BITWIDTH, int _WORD_WIDTH, class _WORD_MUL>
ac_int<_BITWIDTH, false> l1_mont_mul_mw(
    const ac_int<_BITWIDTH, false> x,
    const ac_int<_BITWIDTH, false> y,
    const ac_int<_BITWIDTH, false> q,
    const ac_int<_BITWIDTH, false> q_prime,
    _WORD_MUL &word_mul
) {
    using wd = words<_BITWIDTH, _WORD_WIDTH>;
    typedef ac_int<_WORD_WIDTH, false> word_t;
    typedef ac_int<2*_WORD_WIDTH, false> word_2x_t;
    typedef ac_int<wd::PAD+_WORD_WIDTH+2, false> acc_t; // A + x_i*y + u_i*m
    static constexpr int TOP = _BITWIDTH - (wd::N-1)*_WORD_WIDTH; // bits in the top word

    ac_int<wd::PAD, false> xp = x, yp = y, qp = q;
    word_t q_prime_0 = q_prime.template slc<_WORD_WIDTH>(0);
    ac_int<wd::PAD+1, false> A = 0; // 1. A <- 0, and A < 2m after each step

    // 2.
    for (int i = 0; i < wd::N; i++) {
        bool top = (i == wd::N-1);
        word_t a_0 = A.template slc<_WORD_WIDTH>(0);
        word_t x_i = xp.template slc<_WORD_WIDTH>(i*_WORD_WIDTH);
        word_t y_0 = yp.template slc<_WORD_WIDTH>(0);

        // 2.1 u_i <- (a_0 + x_i*y_0)*m' mod b
        word_2x_t prod;
        word_mul.run(x_i, y_0, prod);
        word_t axy = (a_0 + prod).template slc<_WORD_WIDTH>(0);
        word_mul.run(axy, q_prime_0, prod);
        word_t u_i = prod.template slc<_WORD_WIDTH>(0);
        if (top) {
            u_i = u_i.template slc<TOP>(0);
        }

        // 2.2 A <- (A + x_i*y + u_i*m) / b
        acc_t x_i_y = 0;
        acc_t u_i_q = 0;
        for (int j = 0; j < wd::N; j++) {
            word_mul.run(x_i, yp.template slc<_WORD_WIDTH>(j*_WORD_WIDTH), prod);
            x_i_y += ((acc_t)prod) << (j*_WORD_WIDTH);
            word_mul.run(u_i, qp.template slc<_WORD_WIDTH>(j*_WORD_WIDTH), prod);
            u_i_q += ((acc_t)prod) << (j*_WORD_WIDTH);
        }
        acc_t sum = A + x_i_y + u_i_q;
        A = top ? (sum >> TOP) : (sum >> _WORD_WIDTH);
    }

    // 3. If A >= m then A <- A - m
    ac_int<wd::PAD+2, true> A_minus_q = A - qp;
    return (!A_minus_q[wd::PAD+1]) ? (ac_int<_BITWIDTH, false>)A_minus_q
                                   : (ac_int<_BITWIDTH, false>)A;
}

// https://cacr.uwaterloo.ca/hac/about/chap14.pdf
// 14.42 Algorithm Barrett modular reduction, of a word-serial t = x*y
// Note: k words, _WORD_WIDTH = log2(b), q = m. The MSB of m must not be 0.
// mu = floor(2^2n / m) is computed from n, so the shifts follow n: when b
// divides n they are b^(k-1) and b^(k+1), as in HAC.
template<int _BITWIDTH, int _WORD_WIDTH, class _WORD_MUL>
ac_int<_BITWIDTH, false> l1_barrett_mul_mw(
    const ac_int<_BITWIDTH, false> x,
    const ac_int<_BITWIDTH, false> y,
    const ac_int<_BITWIDTH, false> q,
    const ac_int<2*_BITWIDTH, false> mu_in,
    _WORD_MUL &word_mul
) {
    using wd = words<_BITWIDTH, _WORD_WIDTH>;
    static constexpr int S1 = _WORD_WIDTH * (wd::N-1); // below n, so 2^S1 <= m
    static constexpr int S2 = 2*_BITWIDTH - S1;
    static constexpr int Q1W = 2*_BITWIDTH - S1;

    ac_int<2*_BITWIDTH, false> t = l0_int_mul_mw<_BITWIDTH, _BITWIDTH, _WORD_WIDTH>(x, y, word_mul);
    ac_int<_BITWIDTH+1, false> mu = mu_in.template slc<_BITWIDTH+1>(0); // mu < 2^(n+1)

    // 1. q1 = floor(t / b^(k-1)), q2 = q1 * mu, q3 = floor(q2 / b^(k+1))
    ac_int<Q1W, false> q1 = t.template slc<Q1W>(S1);
    ac_int<Q1W+_BITWIDTH+1, false> q2 = l0_int_mul_mw<Q1W, _BITWIDTH+1, _WORD_WIDTH>(q1, mu, word_mul);
    ac_int<_BITWIDTH, false> q3 = q2.template slc<_BITWIDTH>(S2); // q3 <= t/m < m

    // 2. r = t - q3*m, which is below 3m, so its low n+2 bits are all of it.
    // Wrapping in n+2 bits is 3. If r < 0 then r <- r + b^(k+1).
    ac_int<2*_BITWIDTH, false> q3m = l0_int_mul_mw<_BITWIDTH, _BITWIDTH, _WORD_WIDTH>(q3, q, word_mul);
    ac_int<_BITWIDTH+2, false> r = t.template slc<_BITWIDTH+2>(0) - q3m.template slc<_BITWIDTH+2>(0);

    // 4. While r >= m do r <- r - m, which runs at most twice
    ac_int<_BITWIDTH+2, true> path1 = r - 2*q;
    ac_int<_BITWIDTH+1, true> path2 = r - q;
    return (!path1[_BITWIDTH+1]) ? (ac_int<_BITWIDTH, false>)path1 :
           (!path2[_BITWIDTH])   ? (ac_int<_BITWIDTH, false>)path2 :
                                   (ac_int<_BITWIDTH, false>)r;
}

#endif /* _L1_MOD_MUL_MW_H_ */
