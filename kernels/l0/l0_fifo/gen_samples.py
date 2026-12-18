from collections import deque

from tessera.samples import get_rng, write_csvs


class Model:
    "The queue, with one row and one golden per run call. The design keeps its state across tests."

    def __init__(self, depth):
        self.depth = depth
        self.queue = deque()
        self.test = 0
        self.samples, self.goldens = [], []

    def call(self, push=False, wdata=0, pop=False):
        # Both see the queue from before the call
        valid = pop and bool(self.queue)
        accept = push and len(self.queue) < self.depth
        rdata = self.queue.popleft() if valid else 0
        if accept:
            self.queue.append(wdata)
        self.samples.append((self.test, int(push), wdata, int(pop)))
        self.goldens.append((self.test, rdata, int(valid),
                             int(len(self.queue) == self.depth), int(not self.queue)))


def generate(design, sweep_flags):
    depth, bits = design.design["depth"], design.design["bitwidth"]
    num_samples = sweep_flags.get("num_test_samples", 10)
    rng = get_rng()
    word = lambda: rng.getrandbits(bits)
    m = Model(depth)

    # Push words, then pop them in the same order
    for _ in range(min(depth, 4)):
        m.call(push=True, wdata=word())
    while m.queue:
        m.call(pop=True)

    # A push and a pop in the same call
    m.test += 1
    m.call(push=True, wdata=word())
    for _ in range(4):
        m.call(push=True, wdata=word(), pop=True)
    m.call(pop=True)

    # Fill to full, a push when full, a push and a pop in one call when full,
    # drain to empty, a pop when empty, a push and a pop in one call when empty
    m.test += 1
    while len(m.queue) < depth:
        m.call(push=True, wdata=word())
    m.call(push=True, wdata=word())
    m.call(push=True, wdata=word(), pop=True)
    while m.queue:
        m.call(pop=True)
    m.call(pop=True)
    m.call(push=True, wdata=(1 << bits) - 1, pop=True)
    m.call(pop=True)

    # Head and tail wrap around several times
    m.test += 1
    for i in range(3 * depth):
        m.call(push=True, wdata=word())
        if i % 3:
            m.call(pop=True)
    while m.queue:
        m.call(pop=True)

    # Random pushes and pops
    m.test += 1
    for _ in range(num_samples):
        m.call(push=rng.random() < 0.55, wdata=word(), pop=rng.random() < 0.5)

    write_csvs(m.samples, m.goldens, design.build_dir)
