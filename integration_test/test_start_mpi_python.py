import sys
from pathlib import Path

import ymmsl
from ymmsl.v0_2 import resolve_timelines

from libmuscle.manager.hammer import flatten
from libmuscle.manager.manager import Manager
from libmuscle.manager.run_dir import RunDir


def test_start_mpi_python(tmpdir, mpi_exec_model):
    tmppath = Path(str(tmpdir))

    # find our test components and their requirements
    test_component = Path(__file__).parent / "component_test.py"
    mpi_test_component = Path(__file__).parent / "mpi_component_test.py"

    # make config
    ymmsl_text = f"""
ymmsl_version: v0.2
description: Configuration to test starting Python models with MPI
models:
- name: test_model
  description: Macro-micro model with an MPI implementation
  components:
    macro:
      ports:
        o_i: out
        s: in
      description: The macro model
      implementation: component
    micro:
      ports:
        f_init: init
        o_f: result
      description: The micro model, parallel version
      implementation: mpi_component
  conduits:
    macro.out: micro.init
    micro.result: macro.in
programs:
  component:
    executable: {sys.executable}
    args: {test_component}
  mpi_component:
    executable: {sys.executable}
    args: {mpi_test_component}
    execution_model: {mpi_exec_model}
resources:
  test_model.macro:
    threads: 1
  test_model.micro:
    mpi_processes: 2
"""

    config = ymmsl.load_as(ymmsl.v0_2.Configuration, ymmsl_text)
    for model in config.models.values():
        resolve_timelines(model)
    flat_config = flatten(config)

    # set up
    run_dir = RunDir(tmppath / "run")

    # launch MUSCLE Manager with simulation
    manager = Manager(flat_config, run_dir, "DEBUG")
    try:
        manager.start_instances()
    except:  # noqa
        manager.stop()
        raise
    success = manager.wait()

    # check that all went well
    assert success
