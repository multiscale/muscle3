import logging
from typing import cast

from mpi4py import MPI
import numpy as np

from libmuscle import Grid, Instance, Message
from ymmsl import Operator


def reaction() -> None:
    """A simple exponential reaction model on a 1D grid.
    """
    ROOT_RANK = 0
    rank = MPI.COMM_WORLD.Get_rank()
    num_ranks = MPI.COMM_WORLD.Get_size()
    instance = Instance({
            Operator.F_INIT: ['initial_state'],     # 1D Grid
            Operator.O_F: ['final_state']},         # 1D Grid
            communicator=MPI.COMM_WORLD, root=ROOT_RANK)

    while instance.reuse_instance():
        # F_INIT
        t_max = instance.get_setting('t_max', 'float')
        dt = instance.get_setting('dt', 'float')
        k = instance.get_setting('k', 'float')

        U = np.zeros([0], dtype=np.double)
        U_all = np.zeros([0], dtype=np.double)
        U_size = np.zeros([1], dtype=np.int64)
        t_cur = 0.0
        t_end = 0.0

        msg = instance.receive('initial_state')
        if rank == ROOT_RANK:
            U_all = msg.data.array.copy()
            t_cur = msg.timestamp
            t_end = t_cur + t_max

            U_size[0] = len(U_all) // num_ranks
            if U_size[0] * num_ranks != len(U_all):
                instance.error_shutdown("State does not divide evenly")
                raise RuntimeError("State does not divide evenly")

        MPI.COMM_WORLD.Bcast(U_size)
        U = np.zeros([U_size[0]])

        MPI.COMM_WORLD.Scatter(U_all, U, ROOT_RANK)
        t_cur = MPI.COMM_WORLD.bcast(t_cur, ROOT_RANK)
        t_end = MPI.COMM_WORLD.bcast(t_end, ROOT_RANK)

        while t_cur + dt < t_end:
            # O_I

            # S
            U += k * U * dt
            t_cur += dt

        # O_F
        U_all_list = MPI.COMM_WORLD.gather(U)
        if rank == ROOT_RANK:
            U_all = np.concat(cast(list, U_all_list))
            instance.send('final_state', Message(t_cur, data=Grid(U_all, ['x'])))


if __name__ == '__main__':
    logging.basicConfig()
    logging.getLogger().setLevel(logging.INFO)
    reaction()
