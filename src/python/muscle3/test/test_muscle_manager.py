from pathlib import Path

import pytest
import ymmsl

from muscle3.muscle_manager import load_files


def test_malformed_import_is_configuration_error(tmp_path: Path, capsys) -> None:
    # A missing kind is invalid yMMSL, not a bug in libmuscle.
    config = tmp_path / "plasma_only.ymmsl"
    config.write_text(
        "ymmsl_version: v0.2\n\nimports:\n- from ttb_example.reactor import reactor\n"
    )

    with pytest.raises(SystemExit) as exc_info:
        load_files([str(config)])

    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert f"Error in configuration file '{config}':" in err
    assert "from ttb_example.reactor import reactor" in err
    assert "Traceback" not in err
    assert "bug in libmuscle" not in err


def test_runtime_error_subclass_keeps_bug_hint(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # Only a plain RuntimeError is treated as invalid input.
    def load(_: Path) -> None:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(ymmsl, "load", load)
    config = tmp_path / "model.ymmsl"
    config.write_text("ymmsl_version: v0.2\n")

    with pytest.raises(SystemExit):
        load_files([str(config)])

    err = capsys.readouterr().err
    assert f"Error while loading configuration file '{config}':" in err
    assert "Traceback" in err
