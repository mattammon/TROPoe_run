"""Frozen-linear Channel-2 experimental design at unit prior weight."""
import numpy as np
from scipy.linalg import cho_factor, cho_solve, cholesky, solve_triangular, svdvals


def experiment(analysis, target):
    """Marginalize inactive/omitted measurements; condition all designs on shared auxiliaries."""
    meta = analysis['meta']
    precision = analysis['raw']['SmInv']
    active = np.flatnonzero(np.any(precision != 0, axis=1))
    precision = precision[np.ix_(active, active)]
    if not active.size:
        raise ValueError('No active observation precision.')
    if np.count_nonzero(precision) == len(active):
        if np.any(precision.diagonal() <= 0):
            raise ValueError('Observation precision must be positive.')
        noise = np.diag(1 / precision.diagonal())
    else:
        noise = cho_solve(cho_factor((precision + precision.T) / 2), np.eye(len(active)))
    k = analysis['K'][active]
    h = k @ analysis['sa_root']
    ir = meta['obs_flag'][active] == 1
    usable = ir & ~analysis['sentinel'][active] & np.any(k != 0, axis=1)
    rows = np.flatnonzero(usable)
    rows = rows[np.argsort(meta['obs_dimension'][active][rows])]
    if not len(rows):
        raise ValueError('No usable infrared rows in this iteration.')
    aux = np.flatnonzero(~ir & ~analysis['sentinel'][active])
    cov = h @ h.T + noise
    prior_var = np.diag(analysis['raw']['Sa'])[target]
    if not len(prior_var) or np.any(prior_var <= 0):
        raise ValueError('Select native levels with positive prior variance.')
    cross = analysis['sa_root'][target] @ h.T / np.sqrt(prior_var[:, None])
    c = cov[np.ix_(rows, rows)]
    b = cross[:, rows]
    if len(aux):
        bridge = cho_solve(cho_factor(cov[np.ix_(aux, aux)]), cov[np.ix_(aux, rows)])
        c -= cov[np.ix_(rows, aux)] @ bridge
        b -= cross[:, aux] @ bridge
    # SVD describes IR alone. The selection objective below conditions on auxiliaries.
    return dict(wn=meta['obs_dimension'][active][rows], h=h[rows], noise=noise[np.ix_(rows, rows)],
                profiles=k[rows][:, target] * np.sqrt(prior_var), c=c, b=b)


def gain(design, rows):
    """Mean fraction of original target variance removed beyond the auxiliary baseline."""
    rows = np.asarray(rows, dtype=int)
    if not rows.size:
        return 0.
    b = design['b'][:, rows]
    c = design['c'][np.ix_(rows, rows)]
    return float(np.sum(b * cho_solve(cho_factor(c), b.T).T) / len(b))


def greedy(design, budget):
    """Condition remaining candidate covariances after each selected element."""
    c, b = design['c'].copy(), design['b'].copy()
    available = np.ones(len(c), bool)
    picks, gains = [], []
    for _ in range(min(budget, len(c))):
        variance = np.diag(c)[available]
        if np.any(variance <= 0):
            raise ValueError('Conditional measurement variance lost positive definiteness.')
        scores = np.sum(b[:, available] ** 2, axis=0) / (len(b) * variance)
        j = np.flatnonzero(available)[np.argmax(scores)]
        picks.append(j)
        gains.append(float(scores.max()))
        column = c[:, j] / np.sqrt(c[j, j])
        b -= np.outer(b[:, j] / np.sqrt(c[j, j]), column)
        c -= np.outer(column, column)
        available[j] = False
    return np.array(picks), np.array(gains)


def modes(design, rows):
    noise = design['noise'][np.ix_(rows, rows)]
    if np.count_nonzero(noise) == len(rows):
        whitened = design['h'][rows] / np.sqrt(noise.diagonal()[:, None])
    else:
        whitened = solve_triangular(cholesky(noise, lower=True), design['h'][rows], lower=True)
    s = svdvals(whitened)
    return s, 1 - 1 / (1 + s*s)


def uniform_rows(order, budget):
    return order[np.linspace(0, len(order)-1, budget).round().astype(int)]
