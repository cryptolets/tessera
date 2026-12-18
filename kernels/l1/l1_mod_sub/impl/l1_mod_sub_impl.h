#ifndef _L1_MOD_SUB_H_
#define _L1_MOD_SUB_H_

#include <ac_int.h>
#include "params.h"
#include "l0_int_add_impl.h"
#include "l0_int_sub_impl.h"
#include "word_helper.h"
#include "l1_mod_sub_mw.h"

template<class _FIELD, int _WORD_WIDTH = word_width_for(_FIELD::W)>
class l1_mod_sub_impl {
    l0_int_sub_impl<_FIELD::W>   int_sub_inst;
    l0_int_add_impl<_FIELD::W+1> int_add_inst;

public:
    void run(
        const ac_int<_FIELD::W, false> a,
        const ac_int<_FIELD::W, false> b,
        const ac_int<_FIELD::W, false> q,
        ac_int<_FIELD::W, false> &z
    ) {
        if constexpr (_WORD_WIDTH) {
            z = l1_mod_sub_mw<_FIELD::W, _WORD_WIDTH>(a, b, q);
        } else {
            ac_int<_FIELD::W+1, true>  diff;
            ac_int<_FIELD::W+2, false> adder_out;

            int_sub_inst.run(a, b, diff);
            int_add_inst.run(diff, q, adder_out);

            // Add q back only when the difference went negative
            z = (!diff[_FIELD::W]) ? (ac_int<_FIELD::W, false>)diff :
                                     (ac_int<_FIELD::W, false>)adder_out;
        }
    }
};

#endif /* _L1_MOD_SUB_H_ */
