from mpi4py import MPI
from ymmsl.v0_2 import Operator

from libmuscle import Instance, Message


def component() -> None:
    num_ranks = MPI.COMM_WORLD.size
    assert num_ranks == 2
    rank = MPI.COMM_WORLD.rank

    instance = Instance(
        {
            Operator.F_INIT: ["init"],
            Operator.O_I: ["out"],
            Operator.S: ["in"],
            Operator.O_F: ["result"],
        },
        mpi=True,
    )

    while instance.reuse_instance():
        # F_INIT
        print(f"{rank} Before F_INIT")
        default_init_msg = Message(0.0, data=None)
        init_msg = instance.receive("init", default=default_init_msg)

        cur = MPI.COMM_WORLD.bcast(init_msg.data)

        for i in range(10):
            # O_I
            print(f"{rank} Before O_I {cur} {i}")
            out_msg = Message(float(i), data=i)
            instance.send("out", out_msg)

            # S
            print(f"{rank} Before S {cur} {i}")
            in_msg = instance.receive("in", default=out_msg)
            print(f"{rank} bcast data")
            in_data = MPI.COMM_WORLD.bcast(in_msg.data)
            print(f"{rank} bcast data, got {in_data}")
            assert in_data == i

        # O_F
        print(f"{rank} Before O_F")
        instance.send("result", init_msg)

    print("Finishing successfully")


if __name__ == "__main__":
    component()
