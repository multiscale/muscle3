from ymmsl.v0_2 import Operator

from libmuscle import Instance, Message


def component() -> None:
    instance = Instance(
        {
            Operator.F_INIT: ["init"],
            Operator.O_I: ["out"],
            Operator.S: ["in"],
            Operator.O_F: ["result"],
        }
    )

    while instance.reuse_instance():
        # F_INIT
        default_init_msg = Message(0.0, data=None)
        init_msg = instance.receive("init", default=default_init_msg)

        for i in range(10):
            # O_I
            out_msg = Message(float(i), data=i)
            instance.send("out", out_msg)

            # S
            in_msg = instance.receive("in", default=out_msg)
            assert in_msg.data == i

        # O_F
        instance.send("result", init_msg)


if __name__ == "__main__":
    component()
