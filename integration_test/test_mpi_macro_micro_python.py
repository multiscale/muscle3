from pathlib import Path

from muscle3.test.conftest import run_manager_with_actors

from .test_mpi_macro_micro import macro


def test_mpi_macro_micro_python(tmpdir: Path, mmp_server_config_simple: str) -> None:
    actors = {
        "macro": ("python", macro),
        "micro": ("mpipython", "mpi_micro_model_python.py", "2"),
    }  # 2 processes
    run_manager_with_actors(mmp_server_config_simple, tmpdir, actors)
