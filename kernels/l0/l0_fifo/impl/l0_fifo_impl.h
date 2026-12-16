#ifndef _L0_FIFO_IMPL_H_
#define _L0_FIFO_IMPL_H_

#include <ac_int.h>
#include "params.h"

// A first-in, first-out queue of _DEPTH words of _BITWIDTH bits, as a ring
// buffer on the array mem. A push to a full queue is ignored.
template<int _DEPTH, int _BITWIDTH>
class l0_fifo_impl {
    typedef ac_int<ac::nbits<_DEPTH - 1>::val, false> addr_t;

    ac_int<_BITWIDTH, false> mem[_DEPTH];
    addr_t head; // the next word to pop
    addr_t tail; // where the next push goes
    ac_int<ac::nbits<_DEPTH>::val, false> count;

    static addr_t next(const addr_t addr) { return addr == _DEPTH - 1 ? addr_t(0) : addr_t(addr + 1); }

public:
    l0_fifo_impl() : head(0), tail(0), count(0) {}

    bool full() const { return count == _DEPTH; }
    bool empty() const { return count == 0; }

    void push(const ac_int<_BITWIDTH, false> data) {
        if (full()) return;
        mem[tail] = data;
        tail = next(tail);
        count++;
    }

    // False when the queue is empty
    bool pop(ac_int<_BITWIDTH, false> &data) {
        if (empty()) return false;
        data = mem[head];
        head = next(head);
        count--;
        return true;
    }

    // At most one push and one pop, both accepted on the queue from before the
    // call. So a pop from an empty queue and a push to a full queue are
    // ignored. rdata is 0 when not valid. full and empty give the state after
    // the call.
    void run(
        const bool push,
        const ac_int<_BITWIDTH, false> wdata,
        const bool pop,
        ac_int<_BITWIDTH, false> &rdata,
        bool &valid,
        bool &full,
        bool &empty
    ) {
        const bool do_pop = pop && count != 0;
        const bool do_push = push && count != _DEPTH;

        // Both only when the queue is neither empty nor full, so head and tail differ
        rdata = do_pop ? mem[head] : ac_int<_BITWIDTH, false>(0);
        if (do_push) mem[tail] = wdata;

        if (do_pop) head = next(head);
        if (do_push) tail = next(tail);
        if (do_push && !do_pop) count++;
        if (do_pop && !do_push) count--;

        valid = do_pop;
        full = count == _DEPTH;
        empty = count == 0;
    }
};

#endif /* _L0_FIFO_IMPL_H_ */
