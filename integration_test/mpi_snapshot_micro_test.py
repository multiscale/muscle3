from mpi4py import MPI
from ymmsl import Operator

from libmuscle import Instance, InstanceFlags, Message


def mpi_micro() -> None:
    rank = MPI.COMM_WORLD.Get_rank()

    instance = Instance(
        {Operator.F_INIT: ["f_i"], Operator.O_F: ["o_f"]},
        InstanceFlags.USES_CHECKPOINT_API,
        MPI.COMM_WORLD,
        0,
        mpi=True,
    )

    while instance.reuse_instance():
        dt = instance.get_setting("dt", "float")
        t_max = instance.get_setting("t_max", "float")
        t_cur = -1.0
        t_stop = -1.0
        i = -1

        if instance.resuming():
            if rank == 0:
                msg = instance.load_snapshot()
                t_cur = msg.timestamp
                # load state from message
                i = msg.data[0]
                t_stop = msg.data[1]

            t_cur = MPI.COMM_WORLD.bcast(t_cur)
            i = MPI.COMM_WORLD.bcast(i)
            t_stop = MPI.COMM_WORLD.bcast(t_stop)

        if instance.should_init():
            msg = instance.receive("f_i")
            if rank == 0:
                t_cur = msg.timestamp
                i = msg.data
                t_stop = t_cur + t_max

            t_cur = MPI.COMM_WORLD.bcast(t_cur)
            i = MPI.COMM_WORLD.bcast(i)
            t_stop = MPI.COMM_WORLD.bcast(t_stop)

        while t_cur <= t_stop:
            # faux time-integration for testing snapshots
            t_cur += dt

            if instance.should_save_snapshot(t_cur):
                # [Optional] collectively gather state
                if rank == 0:
                    # only root can save
                    instance.save_snapshot(Message(t_cur, data=[i, t_stop]))

        # Message is only sent from root process
        instance.send("o_f", Message(t_cur, data=i))

        if instance.should_save_final_snapshot():
            # [Optional] collectively gather state
            if rank == 0:
                # only root can save
                instance.save_final_snapshot(Message(t_cur, data=[i, t_stop]))


if __name__ == "__main__":
    mpi_micro()
