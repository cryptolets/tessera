from tessera.samples import get_rng, write_csvs


class Model:
    "The memory keeps its data across tests. Each call adds one sample, and each read adds one golden."

    def __init__(self):
        self.mem = {}
        self.test = 0
        self.samples, self.goldens = [], []

    def call(self, re=False, raddr=0, we=False, waddr=0, wdata=0):
        self.samples.append((self.test, int(re), raddr, int(we), waddr, wdata))
        if we:
            self.mem[waddr] = wdata
        if re:
            # Write-first: a read of the address the call writes gives the new data
            assert raddr in self.mem, "a read of an address no call wrote is not defined"
            self.goldens.append((self.test, self.mem[raddr]))


def generate(design, sweep_flags):
    words, bits = design.design["words"], design.design["bitwidth"]
    num_samples = sweep_flags.get("num_test_samples", 10)
    rng = get_rng()
    ones = (1 << bits) - 1
    last = words - 1
    # Each byte holds its own index, so a swapped or shifted slice changes the word
    bytes_pattern = sum(((k + 1) & 0xFF) << (8 * k) for k in range((bits + 7) // 8)) & ones
    m = Model()

    # Write words, then read them back
    data = {a: rng.getrandbits(bits) for a in range(min(words, 8))}
    for a, d in data.items():
        m.call(we=True, waddr=a, wdata=d)
    for a in data:
        m.call(re=True, raddr=a)

    # A read and a write in the same call
    m.test += 1
    for a in data:
        m.call(re=True, raddr=a, we=True, waddr=(a + 1) % len(data), wdata=rng.getrandbits(bits))
    m.call(re=True, raddr=0)

    # First and last address, all zeros and all ones, the byte pattern, overwrite
    m.test += 1
    m.call(we=True, waddr=0, wdata=0)
    m.call(re=True, raddr=0, we=True, waddr=last, wdata=ones)
    m.call(re=True, raddr=last, we=True, waddr=0, wdata=bytes_pattern)
    m.call(re=True, raddr=0)
    m.call(we=True, waddr=last, wdata=bytes_pattern ^ ones)
    m.call(re=True, raddr=last)

    # A read in the call after a write of the same address, then a read and a
    # write of the same address in one call, which reads the new data. Calls
    # back to back hit the same address, also in all zeros and all ones.
    m.test += 1
    for a in (0, last, words // 2):
        m.call(we=True, waddr=a, wdata=rng.getrandbits(bits))
        m.call(re=True, raddr=a, we=True, waddr=a, wdata=rng.getrandbits(bits))
        m.call(re=True, raddr=a)
    for d in (ones, 0, bytes_pattern):
        m.call(re=True, raddr=last, we=True, waddr=last, wdata=d)
    # A same-address call to an address no call wrote before
    fresh = next((a for a in range(words) if a not in m.mem), None)
    if fresh is not None:
        m.call(re=True, raddr=fresh, we=True, waddr=fresh, wdata=rng.getrandbits(bits))

    # Random reads and writes
    m.test += 1
    for _ in range(num_samples):
        re = rng.random() < 0.6
        we = rng.random() < 0.6
        raddr = rng.choice(sorted(m.mem)) if re else 0
        # Force a collision with 25% probability so large memories still exercise the bypass.
        waddr = raddr if re and rng.random() < 0.25 else rng.randrange(words)
        m.call(re=re, raddr=raddr, we=we, waddr=waddr if we else 0,
               wdata=rng.getrandbits(bits) if we else 0)

    write_csvs(m.samples, m.goldens, design.build_dir)
