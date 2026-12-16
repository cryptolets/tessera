#ifndef _L0_SRAM_IMPL_H_
#define _L0_SRAM_IMPL_H_

#include <ac_int.h>
#include "params.h"

// A memory of _WORDS words of _BITWIDTH bits, on SRAM macros or flip-flops
// as kernel.yaml selects
template<int _WORDS, int _BITWIDTH>
class l0_sram_impl {
    ac_int<_BITWIDTH, false> mem[_WORDS];

public:
    ac_int<_BITWIDTH, false> read(const ac_int<ac::nbits<_WORDS - 1>::val, false> addr) {
        return mem[addr];
    }

    void write(const ac_int<ac::nbits<_WORDS - 1>::val, false> addr,
               const ac_int<_BITWIDTH, false> data) {
        mem[addr] = data;
    }

    // At most one read and one write. A read of the address the call writes
    // gives the new data (write-first). The bypass gives it, so the result does
    // not depend on what a macro reads when a read and a write collide.
    // rdata is 0 when the call does not read, so the port is always set.
    void run(
        const bool re,                                         // Read enable
        const ac_int<ac::nbits<_WORDS - 1>::val, false> raddr, // Read address
        ac_int<_BITWIDTH, false> &rdata,                       // Read data output
        const bool we,                                         // Write enable
        const ac_int<ac::nbits<_WORDS - 1>::val, false> waddr, // Write address
        const ac_int<_BITWIDTH, false> wdata                   // Write data input
    ) {
        const ac_int<_BITWIDTH, false> stored = re ? read(raddr) : ac_int<_BITWIDTH, false>(0);
        if (we) write(waddr, wdata);
        rdata = !re ? ac_int<_BITWIDTH, false>(0) : (we && raddr == waddr) ? wdata : stored;
    }
};

#endif /* _L0_SRAM_IMPL_H_ */
