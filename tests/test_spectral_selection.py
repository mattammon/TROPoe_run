"""Compare incremental design with direct Bayesian covariance updates."""
import unittest

import numpy as np

from spectral_selection import experiment, gain, greedy, modes


class SelectionTest(unittest.TestCase):
    def test_correlated_errors_and_shared_auxiliary(self):
        rng = np.random.default_rng(12)
        k = rng.normal(size=(7, 4))
        r = rng.normal(size=(7, 7))
        noise = r @ r.T + np.eye(7)
        root = np.diag([3., 2., 1., .5])
        sa = root @ root.T
        analysis = dict(K=k, sa_root=root, raw=dict(Sa=sa, SmInv=np.linalg.inv(noise)),
                        sentinel=np.zeros(7, bool), meta=dict(obs_flag=np.array([1]*6+[5]),
                        obs_dimension=np.arange(7)))
        target = [1, 2]
        d = experiment(analysis, target)

        def posterior(rows):
            kr = k[rows]
            post = np.linalg.inv(np.linalg.inv(sa) + kr.T @
                                 np.linalg.solve(noise[np.ix_(rows, rows)], kr))
            return np.diag(post)[target] / np.diag(sa)[target]

        base = posterior([6])
        picks, added = greedy(d, 6)
        for i, j in enumerate(picks):
            rows = list(picks[:i+1])
            expected = np.mean(base - posterior(rows + [6]))
            self.assertAlmostEqual(gain(d, rows), expected)
            self.assertAlmostEqual(added[:i+1].sum(), expected)
            for candidate in set(range(6)) - set(rows):
                self.assertLessEqual(gain(d, rows[:-1] + [candidate]), expected + 1e-12)
        _, fractions = modes(d, picks)
        kernel = np.eye(4) - np.linalg.inv(np.linalg.inv(sa) + k[:6].T @
                  np.linalg.solve(noise[:6, :6], k[:6])) @ np.linalg.inv(sa)
        self.assertAlmostEqual(fractions.sum(), np.trace(kernel))

    def test_duplicate_and_complementary_profiles(self):
        k = np.array([[1., 0.], [1., 0.], [0., 1.]])
        d = experiment(dict(K=k, sa_root=np.eye(2), raw=dict(Sa=np.eye(2), SmInv=np.eye(3)),
                            sentinel=np.zeros(3, bool), meta=dict(obs_flag=np.ones(3),
                            obs_dimension=np.arange(3))), [0, 1])
        picks, added = greedy(d, 3)
        np.testing.assert_array_equal(picks, [0, 2, 1])
        np.testing.assert_allclose(added, [.25, .25, 1/12])
