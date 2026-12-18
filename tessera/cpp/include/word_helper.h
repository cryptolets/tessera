#ifndef _WORD_HELPER_H_
#define _WORD_HELPER_H_

#include "params.h"

// A design without word_width is full width
#ifndef WORD_WIDTH
#define WORD_WIDTH 0
#endif

// The word width an operand of this width loops over, or 0 for full width.
// Nested operands (2W products, W+1 sums) are not the design's bitwidth,
// so each operand decides by its own width.
constexpr int word_width_for(int width, int word_width = WORD_WIDTH) {
    return (word_width > 0 && word_width < width) ? word_width : 0;
}

// An operand as whole words, the top word zero padded
template<int _WIDTH, int _WORD_WIDTH>
struct words {
    static constexpr int N = (_WIDTH + _WORD_WIDTH - 1) / _WORD_WIDTH;
    static constexpr int PAD = N * _WORD_WIDTH;
};

#endif /* _WORD_HELPER_H_ */
