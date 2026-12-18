import random

from tessera.samples import get_rng, get_fields, get_q, get_rc, write_csvs
from reference.ec import ShortWeierstrass
from reference.coordinates import PointAffine, PointInfinity

# curve_sel bursts that switch the curve on back-to-back inputs
STRESS_PATTERN = [0, 1, 0, 1, 0, 0, 1, 1]


def projective(P, q, rng, Z=None):
    "A random scaling of P, so the formula cannot rely on Z = 1. Infinity is (0 : Z : 0)."
    Z = Z or rng.randrange(1, q)
    if P is PointInfinity:
        return (0, Z, 0)
    return (P.x * Z % q, P.y * Z % q, Z)


def _rand_point(curve, rng):
    P = curve.random_point()
    return P if rng.random() < 0.5 else PointAffine(P.x, -P.y % curve.q)


def generate(design, sweep_flags):
    num_samples = max(sweep_flags.get("num_test_samples", 10), 1)
    rng = get_rng()
    random.seed(rng.randint(0, 1 << 30))  # random_point draws from the random module

    fields = get_fields(design)
    qs = [get_q(design, field=f) for f in fields]
    rcs = [get_rc(design, field=f) for f in fields]
    curves = [ShortWeierstrass(q, int(design.structs[f]["a"]["val"], 16),
                               int(design.structs[f]["b"]["val"], 16))
              for f, q in zip(fields, qs)]

    n_inf = round(num_samples * 0.10)
    n_edge = round(num_samples * 0.05)
    n_stress = round(num_samples * 0.05)
    n_dbl = round(num_samples * 0.20)
    n_rand = num_samples - n_inf - n_edge - n_stress - n_dbl

    pairs = []
    # Infinity and completeness, alternating curves: O+O, O+P, P+O, P+(-P)
    O = PointInfinity
    for i in range(n_inf):
        sel, case = i % 2, (i // 2) % 4
        q, c = qs[sel], curves[sel]
        if case == 0:
            y0, y1 = (1, q - 1) if i < 2 else (None, None)
            pairs.append((sel, O, projective(O, q, rng, y0), O, projective(O, q, rng, y1)))
        elif case == 1:
            P = _rand_point(c, rng)
            pairs.append((sel, O, projective(O, q, rng), P, projective(P, q, rng)))
        elif case == 2:
            P = _rand_point(c, rng)
            pairs.append((sel, P, projective(P, q, rng), O, projective(O, q, rng)))
        else:
            P = _rand_point(c, rng)
            Q = PointAffine(P.x, -P.y % q)
            pairs.append((sel, P, projective(P, q, rng), Q, projective(Q, q, rng)))

    # Boundary Z in {1, 2, q-1}
    for i in range(n_edge):
        sel = i % 2
        q, c = qs[sel], curves[sel]
        zs = (1, 2, q - 1)
        P, Q = _rand_point(c, rng), _rand_point(c, rng)
        pairs.append((sel, P, projective(P, q, rng, zs[i % 3]),
                      Q, projective(Q, q, rng, zs[(i + 1) % 3])))

    # curve_sel stress: back-to-back bursts
    for i in range(n_stress):
        sel = STRESS_PATTERN[i % len(STRESS_PATTERN)]
        q, c = qs[sel], curves[sel]
        P, Q = _rand_point(c, rng), _rand_point(c, rng)
        pairs.append((sel, P, projective(P, q, rng), Q, projective(Q, q, rng)))

    # Doubling: P + P with the same Z, alternating with P + lambda*P
    for i in range(n_dbl):
        sel = i % 2
        q, c = qs[sel], curves[sel]
        P = _rand_point(c, rng)
        P0 = projective(P, q, rng)
        P1 = P0 if (i // 2) % 2 == 0 else projective(P, q, rng)
        pairs.append((sel, P, P0, P, P1))

    # Random rows keep the two curves at 50/50
    n0 = min(max((num_samples + 1) // 2 - sum(p[0] == 0 for p in pairs), 0), n_rand)
    sels = [0] * n0 + [1] * (n_rand - n0)
    rng.shuffle(sels)
    for sel in sels:
        q, c = qs[sel], curves[sel]
        P, Q = _rand_point(c, rng), _rand_point(c, rng)
        pairs.append((sel, P, projective(P, q, rng), Q, projective(Q, q, rng)))

    # The testbench moves the points into the Montgomery domain when the
    # design needs it, so the samples and goldens are plain
    samples, goldens = [], []
    for sel, P, P0, Q, P1 in pairs:
        R = curves[sel].add(P, Q)
        samples.append((sel, *P0, *P1, qs[sel], rcs[sel]))
        goldens.append((0, 0, 1) if R is PointInfinity else (R.x, R.y, 0))

    write_csvs(samples, goldens, design.build_dir)
