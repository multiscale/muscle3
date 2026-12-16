import logging

from mpi4py import MPI
from ymmsl.v0_2 import Operator

from libmuscle import Instance, Message


def micro() -> None:
    rank = MPI.COMM_WORLD.Get_rank()

    instance = Instance({Operator.F_INIT: ["in"], Operator.O_F: ["out"]}, mpi=True)

    i = 0
    while instance.reuse_instance():
        # F_INIT
        assert instance.get_setting("test1", "int") == 13
        assert instance.get_setting("test4", "bool") is True

        msg = instance.receive("in")

        message = msg.data if rank == 0 else ""
        message = MPI.COMM_WORLD.bcast(message)

        assert message == "testing"

        # O_F
        reply = f"testing back {i}"
        instance.send("out", Message(msg.timestamp, data=reply))
        i += 1


if __name__ == "__main__":
    logging.basicConfig()
    micro()
