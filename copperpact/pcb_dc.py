"""Static voltage drop at named terminals of a resistive sheet."""
from math import fsum, isclose, isfinite, sqrt


def _check(ok):
    if not ok:
        raise ValueError("invalid or inconsistent DC port model")


def _factor(matrix):
    """Cholesky factorization also rejects singular or indefinite models."""
    lower = []
    for i, row in enumerate(matrix):
        line = []
        for j in range(i + 1):
            value = row[j] - fsum(x*y for x, y in zip(line, lower[j] if j < i else line))
            if i == j:
                _check(value > 0 and isfinite(value))
                line.append(sqrt(value))
            else:
                line.append(value / lower[j][j])
        lower.append(line)
    return lower


def _solve(lower, rhs):
    y = []
    for row, value in zip(lower, rhs, strict=True):
        y.append((value - fsum(a*b for a, b in zip(row, y))) / row[-1])
    x = [0.] * len(y)
    for i in reversed(range(len(y))):
        x[i] = (y[i] - fsum(lower[j][i]*x[j] for j in range(i+1, len(y)))) / lower[i][i]
    return x


def distribution(reference, transfer, feeds, loads):
    """Solve parallel feeds in milliohms for loads in amperes."""
    def valid(k):
        return type(k) is str and bool(k.strip())

    def number(x):
        return type(x) in (int, float) and 0 <= x <= 1e100

    _check(valid(reference))
    for group in (transfer, feeds, loads):
        _check(type(group) is dict and group and all(map(valid, group)))
    ports = set(transfer) | {reference}
    _check(reference not in transfer and feeds.keys() <= ports and loads.keys() <= ports)
    _check(not feeds.keys() & loads.keys())
    _check(all(number(x) and x > 0 for x in (*feeds.values(), *loads.values())))
    keys = sorted(transfer)
    for row in transfer.values():
        _check(type(row) is dict and row.keys() == transfer.keys() and all(map(number, row.values())))
    for i in keys:
        for j in keys:
            _check(transfer[i][j] == transfer[j][i] <= transfer[i][i])
    _factor([[transfer[i][j] for j in keys] for i in keys])

    def z(i, j):
        return 0. if reference in (i, j) else transfer[i][j]

    # Zff * I + R * I = offset + Zfl * load. The offset enforces KCL.
    src = sorted(feeds)
    lower = _factor([[z(i, j) + (feeds[i] if i == j else 0.) for j in src] for i in src])
    gain = _solve(lower, [1.] * len(src))
    base = _solve(lower, [fsum(z(i, j)*v for j, v in loads.items()) for i in src])
    total = fsum(loads.values())
    _check(fsum(gain) > 0)
    offset = (total - fsum(base)) / fsum(gain)
    amps = {i: a + b*offset for i, a, b in zip(src, base, gain)}
    _check(isclose(fsum(amps.values()), total, rel_tol=1e-9) and min(amps.values()) >= 0)
    flow = {**amps, **{k: -v for k, v in loads.items()}}
    drops = {i: offset - fsum(z(i, j)*v for j, v in flow.items()) for i in sorted(ports)}
    _check(all(isfinite(x) and x >= 0 for x in drops.values()))
    _check(all(isclose(drops[i], feeds[i]*amps[i], rel_tol=1e-8, abs_tol=1e-12) for i in src))
    external = fsum(feeds[i]*v*v for i, v in amps.items())
    power = fsum(loads[i]*drops[i] for i in loads)
    _check(isfinite(power) and power >= external)
    return dict(feed_a=amps, drop_mv=drops, peak_mv=max(drops[i] for i in loads),
                feed_mw=external, plane_mw=power-external, release_allowed=False)


def sense_envelope(reference, transfer, feeds, loads, sense):
    """Bound signed load errors for any split of a fixed total current."""
    nominal = distribution(reference, transfer, feeds, loads)
    _check(type(sense) is str and sense in nominal["drop_mv"]
           and sense not in feeds and sense not in loads)

    def errors(result):
        v = result["drop_mv"]
        delta = [v[k] - v[sense] for k in loads]
        return dict(min_mv=min(delta), max_mv=max(delta), absolute_mv=max(map(abs, delta)))

    total = fsum(loads.values())
    # All load ports remain observation points even when only one draws current.
    corners = {k: errors(distribution(reference, transfer, feeds, {k: total}))
               for k in sorted(loads)}
    return dict(nominal=errors(nominal), corners=corners, sense=sense,
                maximum_mv=max(row["absolute_mv"] for row in corners.values()),
                release_allowed=False)
