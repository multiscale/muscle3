import importlib
import sys
from typing import Any, cast
from warnings import warn

from ymmsl import Settings
from ymmsl.v0_2 import Reference

from libmuscle.mpp_client import MPPClient
from libmuscle.mpp_server import MPPServer


class MPIHelper:
    """Helper class for MPI support.

    Instance needs to do some extra things if we're in an MPI parallel program, and
    inlining those makes the code messy, especially as there's usually two separate
    code paths for with and without MPI. So they're factored out into this helper class
    to help keep things clean.
    """

    def __init__(self, mpi: bool, communicator: Any, root: int | None) -> None:
        """Create an MPIHelper.

        The type of communicator is mpi4py.MPI.Comm | None, but we can't put that in
        without always loading mpi4py, which we don't want.
        """
        if communicator is not None or root is not None:
            mpi = True

        if not mpi and "mpi4py" in sys.modules:
            warn(
                "The mpi4py module is loaded, but Instance is used without MPI support."
                " This will still work with appropriate helper code to ensure that the"
                " Instance is used on only one process, but MUSCLE3 now has native"
                " support for MPI in Python, which is easier and more efficient."
                " Please consider upgrading your code to use it!",
                stacklevel=3,
            )

        self._mpi = None if not mpi else importlib.import_module("mpi4py.MPI")
        if self._mpi:
            if communicator is None:
                communicator = self._mpi.COMM_WORLD

            self._comm = communicator.Dup()
            self._root = root if root is not None else 0

            # TCP barrier
            addrs = []
            if self.is_root():
                self._server = MPPServer()
                addrs = self._server.get_locations()
                self._comm.bcast(addrs, self._root)
            else:
                addrs = self._comm.bcast(addrs, self._root)
                self._client = MPPClient(addrs)

    def is_root(self) -> bool:
        """Return True if we're the root or only process."""
        if self._mpi:
            rank = cast(int, self._comm.Get_rank())
            return rank == self._root

        return True

    def assert_is_root(self) -> None:
        """Assert that this is the root process."""
        if self._mpi:
            rank = cast(int, self._comm.Get_rank())
            assert rank == self._root

    def bcast_settings(self, settings: Settings) -> Settings:
        """Broadcast a Settings object."""
        if self._mpi:
            settings = self._comm.bcast(settings)
        return settings

    def bcast_error(self, error: Exception | None) -> Exception | None:
        """Broadcast an exception."""
        if self._mpi:
            error = self._comm.bcast(error)
        return error

    def bcast_reuse_state(
        self, do_reuse: bool | None, do_resume: bool, do_init: bool
    ) -> tuple[bool | None, bool, bool]:
        """Broadcast reuse state."""
        if self._mpi:
            do_reuse, do_resume, do_init = self._comm.bcast(
                (do_reuse, do_resume, do_init)
            )
        return do_reuse, do_resume, do_init

    def bcast_should_save(self, should_save: bool) -> bool:
        """Broadcast whether to save a snapshot."""
        if self._mpi:
            should_save = self._comm.bcast(should_save)
        return should_save

    def barrier(self) -> None:
        """Execute the TCP barrier.

        This signals on the root process and waits on all other processes. Note that the
        root process does not wait for the non-root processes to have received the
        message, it continues right away. Thus, if one of the non-root processes is last
        to reach the barrier, it doesn't work as a barrier. However, we use this when
        waiting to receive a message, and the receiving is done on the root process, so
        that's always last to reach the barrier, in which case this is correct, and
        adding the extra wait adds a bunch of extra context switches and quite a bit of
        performance loss for small messages.
        """
        if self._mpi:
            rank = self._comm.Get_rank()
            if rank == self._root:
                num_ranks = self._comm.Get_size()
                for i in range(num_ranks):
                    if i != self._root:
                        self._server.deposit(Reference(f"rank[{i}]"), b"")
            else:
                self._client.receive(Reference(f"rank[{rank}]"), None)

    def shutdown(self) -> None:
        """Free resources."""
        if self._mpi:
            # shut down barrier
            if self.is_root():
                self._server.shutdown()
            else:
                self._client.close()

            if self._comm:
                self._comm.Free()
