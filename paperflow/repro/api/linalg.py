"""Linalg: the only linear algebra candidate code may call; it counts factorizations and solves.

    la = Linalg()
    fac = la.factorize(J)          # J: scipy.sparse matrix or 2-D ndarray, square; one factorization counted
    dx = fac.solve(F)              # one solve counted (a 2-D right-hand side counts one solve per column)
    la.counts                      # {'factorizations': 1, 'solves': 1}

Sparse LU (scipy.sparse.linalg.splu, COLAMD ordering): deterministic on one host.  An exactly singular matrix raises
SingularMatrix and a matrix or right-hand side with NaN/Inf raises NonFiniteMatrix; attempts are counted either way.
Candidate code must not call numpy.linalg.solve/inv/lstsq, scipy.sparse.linalg.* solvers or scipy.linalg (the static
scan refuses them and the job driver's profile tracer flags calls that do not come through this class).
"""
from __future__ import annotations

import warnings

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from .errors import LinalgError, NonFiniteMatrix, SingularMatrix, _Sealable


def as_csc(A) -> sp.csc_matrix:
    """A float64 CSC matrix the caller owns: always a copy (S9 harden round 6, K1: scipy shares the data, indices and
    indptr of a sparse matrix of the same format, so a candidate's jacobian() that refills one preallocated matrix would
    otherwise change every Jacobian already handed out or recorded)."""
    if sp.issparse(A):
        M = sp.csc_matrix(A, dtype=float, copy=True)
    else:
        a = np.asarray(A, dtype=float)
        if a.ndim != 2:
            raise LinalgError(f"expected a 2-D matrix, got shape {a.shape}")
        M = sp.csc_matrix(a)
    M.sum_duplicates()
    M.sort_indices()
    return M


class Factor:
    """An LU factorization owned by a Linalg; solve(b) counts one solve per right-hand-side column."""

    __slots__ = ("_lu", "_n", "_counts")

    def __init__(self, lu, n: int, counts: dict):
        self._lu = lu
        self._n = n
        self._counts = counts

    @property
    def shape(self) -> tuple:
        return (self._n, self._n)

    def solve(self, b) -> np.ndarray:
        rhs = np.array(b, dtype=float)
        if rhs.ndim not in (1, 2) or rhs.shape[0] != self._n:
            raise LinalgError(f"right-hand side of shape {rhs.shape} for a {self._n}x{self._n} factor")
        self._counts["solves"] += 1 if rhs.ndim == 1 else rhs.shape[1]
        if not np.all(np.isfinite(rhs)):
            raise NonFiniteMatrix("right-hand side holds NaN or Inf")
        return np.asarray(self._lu.solve(rhs), dtype=float)


class Linalg(_Sealable):
    """Counting factorize/solve.  `counts` is a fresh dict snapshot; Trace reads it at every iterate."""

    def __init__(self):
        self._counts = {"factorizations": 0, "solves": 0}

    @property
    def counts(self) -> dict:
        return dict(self._counts)

    def factorize(self, A) -> Factor:
        self._counts["factorizations"] += 1
        M = as_csc(A)
        n, m = M.shape
        if n != m or n == 0:
            raise LinalgError(f"factorize needs a non-empty square matrix, got {M.shape}")
        if not np.all(np.isfinite(M.data)):
            raise NonFiniteMatrix("matrix holds NaN or Inf")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                lu = spla.splu(M, permc_spec="COLAMD")
        except RuntimeError as e:          # "Factor is exactly singular"
            raise SingularMatrix(str(e)) from None
        return Factor(lu, n, self._counts)
