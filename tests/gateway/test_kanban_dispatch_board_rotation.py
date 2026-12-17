"""Regression for DEVOPS-DISPATCH-FAIR-01: ``tick_once`` must not scan boards in the
same fixed order every call.

``max_in_progress`` is a HOST-level budget shared by every board (``_tick_spawn_budget``
in ``hermes_cli/kanban_db_dispatch.py``). Before this fix, ``tick_once`` always called
``tick_once_for_board`` in ``_board_slugs()``'s fixed order, so a board early in that
order could claim every freed slot on every tick while a board later in the order never
got a turn even with ready work of its own — starvation, not contention.
"""

from __future__ import annotations

from types import SimpleNamespace

from gateway import kanban_watchers_dispatcher as kwd


def _settings():
    # (interval, max_spawn, max_in_progress, failure_limit, stale_timeout_seconds,
    #  reconcile_orphans, default_assignee, max_in_progress_per_profile)
    return kwd._DispatcherSettings(60.0, None, 1, 2, 0, True, None, None)


def _kb(slugs):
    boards = [{"slug": s} for s in slugs]
    return SimpleNamespace(DEFAULT_BOARD="default", list_boards=lambda include_archived=False: boards)


def test_tick_once_rotates_the_board_scan_order(monkeypatch):
    slugs = ["adsb-pipe", "devops", "metint", "sigint"]
    dispatcher = kwd._KanbanDispatcher(_kb(slugs), _settings())

    seen_orders = []
    monkeypatch.setattr(
        kwd._KanbanDispatcher, "tick_once_for_board",
        lambda self, slug: (seen_orders[-1].append(slug), None)[1])

    for _ in range(len(slugs) + 1):
        seen_orders.append([])
        dispatcher.tick_once()

    # Every tick still visits every board exactly once (no board is skipped or doubled).
    for order in seen_orders:
        assert sorted(order) == sorted(slugs)

    # The scan order is NOT the same every tick: an early-order board (``devops``) does not
    # keep first position forever, and every board gets first position within one full cycle.
    first_positions = {order[0] for order in seen_orders[:len(slugs)]}
    assert first_positions == set(slugs), (
        "every board must get first crack at the shared max_in_progress budget "
        "at least once within len(boards) ticks")

    # Rotation wraps: tick N+len(boards) repeats tick N's order.
    assert seen_orders[0] == seen_orders[len(slugs)]


def test_tick_once_rotation_survives_a_board_count_change(monkeypatch):
    """Adding/removing a board mid-run must not crash the modulo rotation."""
    dispatcher = kwd._KanbanDispatcher(_kb(["a", "b"]), _settings())
    monkeypatch.setattr(kwd._KanbanDispatcher, "tick_once_for_board", lambda self, slug: None)

    dispatcher.tick_once()
    dispatcher.kb.list_boards = lambda include_archived=False: [{"slug": "a"}, {"slug": "b"}, {"slug": "c"}]
    # Must not raise (e.g. ZeroDivisionError / stale offset past the new board count).
    dispatcher.tick_once()
    dispatcher.tick_once()


def test_tick_once_with_no_boards_does_not_raise(monkeypatch):
    dispatcher = kwd._KanbanDispatcher(_kb([]), _settings())
    assert dispatcher.tick_once() == []
