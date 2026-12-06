from collections.abc import Callable

import pytest

from libmuscle.api_guard import APIGuard


@pytest.mark.parametrize("is_root", [False, True])
def test_no_checkpointing_support(is_root: bool):
    guard = APIGuard(False, is_root)
    for _ in range(3):
        guard.verify_reuse_instance()
        guard.reuse_instance_done(True)

    guard.verify_reuse_instance()
    guard.reuse_instance_done(False)


def test_final_snapshot_only(guard: APIGuard, is_root: bool):
    for i in range(4):
        guard.verify_reuse_instance()
        guard.reuse_instance_done(True)

        guard.verify_resuming()
        if i == 0:
            guard.resuming_done(True)

            if is_root:
                guard.verify_load_snapshot()
                guard.load_snapshot_done()
            else:
                with pytest.raises(RuntimeError, match="called from the root"):
                    guard.verify_load_snapshot()
        else:
            guard.resuming_done(False)

        guard.verify_should_init()
        guard.should_init_done()

        guard.verify_should_save_final_snapshot()
        if i == 2:
            guard.should_save_final_snapshot_done(True)

            if is_root:
                guard.verify_save_final_snapshot()
                guard.save_final_snapshot_done()
            else:
                with pytest.raises(RuntimeError, match="called from the root"):
                    guard.verify_save_final_snapshot()
        else:
            guard.should_save_final_snapshot_done(False)

    guard.verify_reuse_instance()
    guard.reuse_instance_done(False)


def test_full_checkpointing(guard: APIGuard, is_root: bool):
    for i in range(4):
        guard.verify_reuse_instance()
        guard.reuse_instance_done(True)

        guard.verify_resuming()
        if i == 0:
            guard.resuming_done(True)

            if is_root:
                guard.verify_load_snapshot()
                guard.load_snapshot_done()
            else:
                with pytest.raises(RuntimeError, match="called from the root"):
                    guard.verify_load_snapshot()
        else:
            guard.resuming_done(False)

        guard.verify_should_init()
        guard.should_init_done()

        for j in range(3):
            guard.verify_should_save_snapshot()
            guard.should_save_snapshot_done(j < 2)

            if j < 2:
                if is_root:
                    guard.verify_save_snapshot()
                    guard.save_snapshot_done()
                else:
                    with pytest.raises(RuntimeError, match="called from the root"):
                        guard.verify_save_snapshot()

        guard.verify_should_save_final_snapshot()
        if i == 2:
            guard.should_save_final_snapshot_done(True)

            if is_root:
                guard.verify_save_final_snapshot()
                guard.save_final_snapshot_done()
            else:
                with pytest.raises(RuntimeError, match="called from the root"):
                    guard.verify_save_final_snapshot()
        else:
            guard.should_save_final_snapshot_done(False)

    guard.verify_reuse_instance()
    guard.reuse_instance_done(False)


_api_guard_funs = (
    (APIGuard.verify_reuse_instance, (), False),
    (APIGuard.reuse_instance_done, (True,), False),
    (APIGuard.verify_resuming, (), False),
    (APIGuard.resuming_done, (True,), False),
    (APIGuard.verify_load_snapshot, (), True),
    (APIGuard.load_snapshot_done, (), True),
    (APIGuard.verify_should_init, (), False),
    (APIGuard.should_init_done, (), False),
    (APIGuard.verify_should_save_snapshot, (), False),
    (APIGuard.should_save_snapshot_done, (True,), False),
    (APIGuard.verify_save_snapshot, (), True),
    (APIGuard.save_snapshot_done, (), True),
    (APIGuard.verify_should_save_final_snapshot, (), False),
    (APIGuard.should_save_final_snapshot_done, (True,), False),
    (APIGuard.verify_save_final_snapshot, (), True),
)


def run_until_before(guard: APIGuard, is_root: bool, excluded: Callable) -> None:
    for fun, args, root_only in _api_guard_funs:
        if fun is excluded:
            break
        if is_root or not root_only:
            fun(guard, *args)


def check_all_raise_except(
    guard: APIGuard, is_root: bool, excluded: set[Callable]
) -> None:
    for fun, args, root_only in _api_guard_funs:
        if (
            fun.__name__.startswith("verify_")
            and (is_root or not root_only)
            and fun not in excluded
        ):
            with pytest.raises(RuntimeError):
                fun(guard, *args)

    for fun, args, root_only in _api_guard_funs:
        if (
            fun.__name__.startswith("verify_")
            and (is_root or not root_only)
            and fun in excluded
        ):
            fun(guard, *args)


@pytest.mark.parametrize(
    "fun",
    [
        APIGuard.verify_load_snapshot,
        APIGuard.verify_save_snapshot,
        APIGuard.verify_save_final_snapshot,
    ],
)
def test_missing_step(root_guard: APIGuard, fun: Callable):
    run_until_before(root_guard, True, fun)
    check_all_raise_except(root_guard, True, {fun})


def test_missing_should_init(guard: APIGuard, is_root: bool):
    run_until_before(guard, is_root, APIGuard.verify_should_init)
    check_all_raise_except(guard, is_root, {APIGuard.verify_should_init})


def test_missing_resuming(guard: APIGuard, is_root: bool):
    run_until_before(guard, is_root, APIGuard.verify_resuming)
    check_all_raise_except(guard, is_root, {APIGuard.verify_resuming})


def test_missing_should_save_final(guard: APIGuard, is_root: bool):
    run_until_before(guard, is_root, APIGuard.verify_should_save_final_snapshot)
    check_all_raise_except(
        guard,
        is_root,
        {
            APIGuard.verify_should_save_snapshot,
            APIGuard.verify_should_save_final_snapshot,
        },
    )


def test_double_should_save(root_guard: APIGuard):
    run_until_before(root_guard, True, APIGuard.verify_should_save_snapshot)
    root_guard.verify_should_save_snapshot()
    root_guard.should_save_snapshot_done(True)
    with pytest.raises(RuntimeError):
        root_guard.verify_should_save_snapshot()
