from pathlib import Path

import pytest

from muscle3.muscle_manager import load_files


def test_load_files_reports_recognition_error(tmp_path: Path, capsys) -> None:
    # Invalid yMMSL is a mistake in the input, not a bug in libmuscle.
    config = tmp_path / "model.ymmsl"
    config.write_text("ymmsl_version: v0.2\nmodel:\n  name: m\n")

    with pytest.raises(SystemExit) as exc_info:
        load_files([str(config)])

    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert f"Recognition error while loading configuration file '{config}':" in err
    assert 'Found a key "model", which is not allowed here.' in err
    assert "Traceback" not in err
    assert "bug in libmuscle" not in err
