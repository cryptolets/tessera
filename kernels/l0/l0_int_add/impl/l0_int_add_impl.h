#ifndef _L0_INT_ADD_H_
#define _L0_INT_ADD_H_

#include <ac_int.h>
#include "params.h"
#include "word_helper.h"
#include "l0_int_add_mw.h"

template<int _BITWIDTH, int _WORD_WIDTH = word_width_for(_BITWIDTH)>
class l0_int_add_impl {
public:
    void run(
        const ac_int<_BITWIDTH, false> x,
        const ac_int<_BITWIDTH, false> y,
        ac_int<_BITWIDTH+1, false> &z
    ) {
        if constexpr (_WORD_WIDTH) {
            z = l0_int_add_mw<_BITWIDTH, _WORD_WIDTH>(x, y);
        } else {
            z = x + y;
        }
    }
};

#endif /* _L0_INT_ADD_H_ */
