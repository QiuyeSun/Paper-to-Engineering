"""Bridges and the MH1 zero-flow pruning on small graphs."""
import numpy as np

from iescore.topology import is_bridge_pipe, zero_flow_prune


def test_bridges_in_tree_plus_cycle():
    #  0-1, 1-2, 2-3, 3-1 (cycle), 3-4, parallel pipes 4-5 twice
    fn = np.array([0, 1, 2, 3, 3, 4, 4])
    tn = np.array([1, 2, 3, 1, 4, 5, 5])
    br = is_bridge_pipe(6, fn, tn, 0)
    assert br.tolist() == [True, False, False, False, True, False, False]


def test_prune_zero_demand_side_only():
    fn = np.array([0, 1, 2, 3, 3, 4, 4])
    tn = np.array([1, 2, 3, 1, 4, 5, 5])
    na, pa, iso = zero_flow_prune(6, fn, tn, 0, np.array([0, 0, 1.0, 0, 0, 0]))
    assert na.tolist() == [True, True, True, True, False, False]
    assert pa.tolist() == [True, True, True, True, False, False, False]
    assert iso == []
    na, pa, _ = zero_flow_prune(6, fn, tn, 0, np.array([0, 0, 0, 0, 0, 2.0]))
    assert na.all() and pa.all()


def test_disconnected_nodes():
    na, pa, iso = zero_flow_prune(4, np.array([0, 2]), np.array([1, 3]), 0, np.array([0, 1.0, 0, 1.0]))
    assert na.tolist() == [True, True, False, False] and iso == [3]
