from reference.field import modmul, modinv
from tessera.samples import get_rng, get_fields, get_q, get_rc, write_csvs

# curve_sel bursts that switch the field on back-to-back inputs
STRESS_PATTERN = [0, 1, 0, 1, 0, 0, 1, 1]


def generate(design, sweep_flags):
    bitwidth = design.design["bitwidth"]
    num_samples = max(sweep_flags.get("num_test_samples", 10), 1)
    rng = get_rng()
    fields = get_fields(design)
    qs = [get_q(design, field=f) for f in fields]
    rcs = [get_rc(design, field=f) for f in fields]

    n_edge = round(num_samples * 0.10)
    n_stress = round(num_samples * 0.05)
    n_full = round(num_samples * 0.25)
    n_sub = num_samples - n_edge - n_stress - n_full

    # Edge cases, alternating fields; random edge-value pairs fill any extra slots
    fixed, values = [], []
    for q in qs:
        max_val, mid = q - 1, (q - 1) // 2
        x_inv = rng.randrange(2, q)
        k = rng.randrange(bitwidth // 2, bitwidth - 1)
        j = rng.randrange(bitwidth - k, bitwidth - 1)
        fixed.append([
            (max_val, max_val), (0, max_val), (1, mid),
            (x_inv, modinv(x_inv, q)),          # x * x^-1 = 1
            (1 << k, 1 << j),                   # the product is above q
            (mid, mid), (max_val, 1), (0, 0), (1, 1), (mid + 1, max_val),
            (1 << (bitwidth - 2), 2), (max_val, 2),
        ])
        values.append([0, 1, max_val, mid, mid + 1] + [1 << b for b in range(bitwidth) if (1 << b) < q])

    samples = []
    for i in range(n_edge):
        sel = i % 2
        if i // 2 < len(fixed[sel]):
            x, y = fixed[sel][i // 2]
        else:
            x, y = rng.choice(values[sel]), rng.choice(values[sel])
        samples.append((sel, x, y, qs[sel], rcs[sel]))

    for i in range(n_stress):
        sel = STRESS_PATTERN[i % len(STRESS_PATTERN)]
        samples.append((sel, rng.randrange(qs[sel]), rng.randrange(qs[sel]), qs[sel], rcs[sel]))

    # Random rows take shuffled curve_sel values that keep the two fields at 50/50
    n_rand = n_sub + n_full
    n0 = min(max((num_samples + 1) // 2 - sum(s[0] == 0 for s in samples), 0), n_rand)
    sels = [0] * n0 + [1] * (n_rand - n0)
    rng.shuffle(sels)

    # Sub-bitwidth: x widths spread over 1..bitwidth, y takes a random width
    for i, sel in enumerate(sels[:n_sub]):
        max_val = qs[sel] - 1
        bw_x = 1 + (i * bitwidth) // n_sub
        bw_y = rng.randint(1, bitwidth)
        x = rng.randint(0, min((1 << bw_x) - 1, max_val))
        y = rng.randint(0, min((1 << bw_y) - 1, max_val))
        samples.append((sel, x, y, qs[sel], rcs[sel]))

    # Full-width: both operands in [q/2, q-1]
    for sel in sels[n_sub:]:
        q = qs[sel]
        samples.append((sel, rng.randint(q // 2, q - 1), rng.randint(q // 2, q - 1), q, rcs[sel]))

    # The testbench moves the operands into the Montgomery domain when the
    # design needs it, so the samples and goldens are plain
    goldens = [(modmul(x, y, q),) for _, x, y, q, _ in samples]
    write_csvs(samples, goldens, design.build_dir)
