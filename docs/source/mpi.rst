MUSCLE and MPI
==============

MPI, the Message Passing Interface, is the most widely used communications
middleware for High-Performance Computing. It's very low-level, but also usually
very well optimised, and perhaps more importantly, the standard. Many existing
HPC applications use MPI for communication, either directly or through a
library.

Chances are, therefore, that you will run into a submodel that uses MPI and that
you want to connect to MUSCLE3. MUSCLE3 supports this, but as always with MPI,
some extra care needs to be taken because things run in parallel.

MPI (almost always) follows the Single-Program Multiple Data paradigm. This
means that there are many copies of your program running simultaneously, doing
the same thing to different pieces of the data. Usually the data are related,
so every once in a while the copies need to communicate to implement the
interactions.

MUSCLE-enabled MPI codes also work like this: each MPI process makes an Instance,
each process runs through the reuse loop, and each process calls the send and
receive functions at the same time. Two exceptions are that configuring ports
may only be done in the root process, and getting settings can be done anytime
and anywhere.

This section shows how to use MUSCLE3 with MPI from Python, C++ and Fortran,
based on the same reaction-diffusion model we saw before, but now with a
reaction model that uses MPI. It will help if you've read the Python tutorial,
the part on distributed execution, and the C++ or Fortran section (if relevant)
first, and some experience with MPI or having browsed through a tutorial will
help.

`The source code for the example in this section is here
<https://github.com/multiscale/muscle3/tree/master/docs/source/examples>`_, in
the `python/`, `cpp/` and `fortran/` subdirectories respectively.  You can also
go to ``docs/source/examples`` in the source directory (that's easiest, and
has some handy scripts and a Makefile), or copy-paste the code from here.


Building and running the examples
---------------------------------

If you've done the Python tutorial then you will have a copy of the examples
and a virtual environment all set up, and you can use that to run the MPI
example as well provided that you have OpenMPI or MPICH installed on your
system. The easiest way to do that is through the package manager (e.g.
``apt install libopenmpi40`` on Ubuntu 26.04, or ``brew install open-mpi`` on
macOS). If you can't do that, then you can also activate the virtual
environment in ``python/build/venv`` and use ``pip install openmpi`` to get a
suitable MPI library for use in Python only.

For C++ and Fortran, your existing installation from those respective tutorials
will already have MPI support if you had an MPI library available when you
compiled libmuscle and the examples. Some package managers ship separate
development packages, which you will then also need to be able to compile and
link against the installed library. For example, on Debian-based operating
systems like Ubuntu, you need ``libopenmpi-dev`` installed for OpenMPI to be
detected and used.

If you did not have an MPI implementation installed, then you'll have to
install one and rebuild both libmuscle and the examples.

Once set up, the examples can be run in the same way before, but using a yMMSL
file that specifies the MPI implementation of the reaction model. These are
available in Python, C++, and Fortran.


.. code-block:: bash

  . python/build/venv/bin/activate
  YMMSL_PATH=. muscle_manager --start-all rd_python_mpi.ymmsl rd_settings.ymmsl rd_resources_mpi.ymmsl
  YMMSL_PATH=. muscle_manager --start-all rd_cpp_mpi.ymmsl rd_settings.ymmsl rd_resources_mpi.ymmsl
  YMMSL_PATH=. muscle_manager --start-all rd_fortran_mpi.ymmsl rd_settings.ymmsl rd_resources_mpi.ymmsl


As before, you need to activate the virtual environment to make the
``muscle_manager`` command available.

Note that these examples are compiled with slightly different options compared
to the non-MPI examples, and you should use those as well when compiling your
own MPI-based submodels. See the :ref:`Installing` section for details.

The ``resources`` definitions for MPI models are a bit different from those of
single- or multithreaded models. The ``rd_resources_mpi.ymmsl`` file has this:

.. code-block:: yaml
    :caption: Extract from ``docs/source/examples/rd_resources_mpi.ymmsl``

    resources:
      reaction_diffusion.macro:
        threads: 1
      reaction_diffusion.micro:
        mpi_processes: 2


The macro model is the same single-threaded implementation from the previous
tutorials, and it is still given one thread. For the MPI-enabled micro model,
we specify that we want to use two MPI processes (or ranks). MUSCLE3 will then
allocate two cores instead of one, and start a process on each one.

Some other options are available for specifying MPI resources, for which we refer to
:external+ymmsl:ref:`the yMMSL documentation on resources <resources>`.


MPI Reaction model
------------------

Here is the MPI version of the reaction model in Python, C++ and Fortran:

.. tabs::

    .. group-tab:: Python

        .. literalinclude:: examples/python/reaction_mpi.py
          :caption: ``docs/source/examples/python/reaction_mpi.py``
          :language: python

    .. group-tab:: C++

        .. literalinclude:: examples/cpp/reaction_mpi.cpp
          :caption: ``docs/source/examples/cpp/reaction_mpi.cpp``
          :language: cpp

    .. group-tab:: Fortran

        .. literalinclude:: examples/fortran/reaction_mpi.f90
          :caption: ``docs/source/examples/fortran/reaction_mpi.f90``
          :language: fortran


We'll go through them top to bottom, one piece at a time, focusing on the
differences with the non-MPI versions.

Imports
```````

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            from mpi4py import MPI


        To use MPI in Python, we need the MPI bindings provided by ``mpi4py``.
        While there are other MPI packages for Python, ``mpi4py`` is by far the
        most widely used one, and the only one that MUSCLE3 currently supports.

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            #include <mpi.h>

            #include <libmuscle/libmuscle.hpp>
            #include <ymmsl/ymmsl.hpp>


        In order to use MPI, we need to include the MPI header. The headers for
        libmuscle are unchanged. We will be compiling with ``MUSCLE_ENABLE_MPI``
        defined however, and this changes the API slightly as shown below.

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            use mpi
            use ymmsl
            use libmuscle_mpi


        In Fortran, we use the ``mpi`` module to be able to make MPI calls, and
        ``libmuscle_mpi`` to get the MPI-enabled version of the MUSCLE3 API.

Choosing a root rank
````````````````````

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            def reaction() -> None:
                ROOT_RANK = 0
                rank = MPI.COMM_WORLD.Get_rank()
                num_ranks = MPI.COMM_WORLD.Get_size()

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            void reaction(int argc, char * argv[]) {
                const int root_rank = 0;
                int rank, num_ranks;
                MPI_Comm_rank(MPI_COMM_WORLD, &rank);
                MPI_Comm_size(MPI_COMM_WORLD, &num_ranks);

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            integer, parameter :: root_rank = 0
            integer :: rank, num_ranks, ierr

            call MPI_Comm_rank(MPI_COMM_WORLD, rank, ierr)
            call MPI_Comm_size(MPI_COMM_WORLD, num_ranks, ierr)


In MPI, all parallel processes are equal, but from time to time something must
be done from, to, or in only one of the processes, and so one process needs to
be declared special. This is called the root process, and it's usually the one
with rank zero. That's what we do here as well, and then we ask MPI for the rank
of the current process, and the total number of processes, for later use.

Creating an Instance
````````````````````

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            instance = Instance({
                    Operator.F_INIT: ['initial_state'],     # 1D Grid
                    Operator.O_F: ['final_state']},         # 1D Grid
                    communicator=MPI.COMM_WORLD, root=ROOT_RANK)

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            Instance instance(argc, argv, {
                    {Operator::F_INIT, {"initial_state"}},  // list of double
                    {Operator::O_F, {"final_state"}}},      // list of double
                    MPI_COMM_WORLD, root_rank);

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            ports = LIBMUSCLE_PortsDescription()
            call ports%add(YMMSL_Operator_F_INIT, 'initial_state')
            call ports%add(YMMSL_Operator_O_F, 'final_state')
            instance = LIBMUSCLE_Instance(ports, communicator=MPI_COMM_WORLD, root=root_rank)
            call LIBMUSCLE_PortsDescription_free(ports)


When MUSCLE3 is used in MPI mode, the Instance constructor takes two extra
arguments: an MPI communicator, and the rank of the root process. These default
to MPI_COMM_WORLD and 0, respectively.

For Python only: if the communicator and root rank are omitted, then you have
to pass ``mpi=True`` instead to tell libmuscle that this is an MPI program, as
there is no separate MPI version of libmuscle in Python that has this knowledge
baked in.

MUSCLE3 will create a copy of the given communicator for internal use; the one
you pass must contain all processes in your submodel. MUSCLE3 will do all
communication with other submodels from the process with the given root rank,
and that process is special when sending and receiving as described below.

Reuse loop and settings
```````````````````````

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            while instance.reuse_instance():
                # F_INIT
                t_max = instance.get_setting('t_max', 'float')
                dt = instance.get_setting('dt', 'float')
                k = instance.get_setting('k', 'float')

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            while (instance.reuse_instance()) {
                // F_INIT
                double t_max = instance.get_setting_as<double>("t_max");
                double dt = instance.get_setting_as<double>("dt");
                double k = instance.get_setting_as<double>("k");

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            do while (instance%reuse_instance())
                ! F_INIT
                t_max = instance%get_setting_as_real8('t_max')
                dt = instance%get_setting_as_real8('dt')
                k = instance%get_setting_as_real8('k')


This part is unchanged from the non-MPI versions. This means that all processes
enter the reuse loop together. With MPI enabled, ``reuse_instance()`` is
effectively a collective operation, so it must be called in all processes
simultaneously.

Settings may be obtained at any point and in any MPI process. Getting a setting
value does not require any MPI activity, so it can be done in any way you like
as long as it's within the reuse loop.

Distributed state
`````````````````

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            U = np.zeros([0], dtype=np.double)
            U_all = np.zeros([0], dtype=np.double)
            U_size = np.zeros([1], dtype=np.int64)
            t_cur = 0.0
            t_end = 0.0

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            std::vector<double> U, U_all;
            int U_size;
            double t_cur, t_end;

    .. group-tab:: Fortran

        .. code-block:: Fortran
            :caption: Fortran

            real (selected_real_kind(15)) :: t_cur, t_max, t_end, dt, k
            integer :: i, U_size, U_all_size
            real (selected_real_kind(15)), dimension(:), allocatable :: U, U_all


The state of the reaction model is a vector of doubles. In this MPI version,
we'll be dividing that state among the processes, so that they can each process
a part of it. The ``U`` variable exists in each process and contains its piece
of the total state. ``U_all`` contains the complete state in the root process,
and it's empty in the rest of the processes. ``U_size`` is the size of ``U``,
and then we have ``t_cur`` and ``t_end`` in all processes, containing
respectively the current simulation time, and the time at which to end the
current run.

Receiving messages
``````````````````

Next, it's time to receive the initial state:

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            msg = instance.receive('initial_state')

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            auto msg = instance.receive("initial_state");

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            rmsg = instance%receive('initial_state')


The ``receive()`` function is another collective operation, so it must be called
in all processes. All processes will block until a message is received. The
message will be returned in the root process (as designated when creating the
Instance), in all other processes, an empty dummy message is returned.

This may seem a bit odd (why not just receive only in the root process, or
return the received message in all processes), but it has a good reason. When
MPI needs to wait for something, it goes into a loop that continuously checks
whether the event has occurred (a spinloop). This keeps the CPU core it's
running on fully loaded. If you received only in the root process, and then
used a broadcast operation to distribute data, the root process would block
(without using CPU) on the network receive call until the other model was done,
while all other processes would spin frantically, keeping almost all your cores
occupied.

Since macro-micro models alternate execution, it's often nice if you can put
them on the same cores (and MUSCLE3 will do so for you), but that only works
if the waiting model doesn't load them when it's not running. MUSCLE solves
this problem using a TCP-based barrier. You call ``receive()`` in all
processes, and they will all block on a network receive call, without using
CPU, until a message is received and they can continue.

The message is then sent only to the root, because MUSCLE does not know whether
it needs to be broadcast to all processes, or distributed somehow. You'll have
to do that part yourself.

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            if rank == ROOT_RANK:
                U_all = msg.data.array.copy()
                t_cur = msg.timestamp
                t_end = t_cur + t_max

                U_size[0] = len(U_all) // num_ranks
                if U_size[0] * num_ranks != len(U_all):
                    instance.error_shutdown("State does not divide evenly")
                    raise RuntimeError("State does not divide evenly")

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            if (rank == root_rank) {
                DataConstRef data(msg.data());
                U_all.resize(data.size());
                for (int i = 0; i < data.size(); ++i)
                    U_all[i] = data[i].as<double>();

                t_cur = msg.timestamp();
                t_end = t_cur + t_max;

                U_size = U_all.size() / num_ranks;
                if (U_size * num_ranks != U_all.size()) {
                    instance.error_shutdown("State does not divide evenly");
                    throw std::runtime_error("State does not divide evenly");
                }
            }

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            if (rank == root_rank) then
                rdata = rmsg%get_data()
                U_all_size = rdata%size()
                allocate (U_all(U_all_size))
                call rdata%elements(U_all)
                call LIBMUSCLE_DataConstRef_free(rdata)

                t_cur = rmsg%timestamp()
                t_end = rmsg%timestamp() + t_max
                call LIBMUSCLE_Message_free(rmsg)

                U_size = U_all_size / num_ranks
                if (U_size * num_ranks /= U_all_size) then
                    call instance%error_shutdown('State does not divide evenly')
                    print *, 'State does not divide evenly'
                    stop
                end if
            end if


Here, we start in the root process only by unpacking the received list into
``U_all``, and by setting the current and final times. We also calculate the
size of the per-process portion of the state, and check that it divides evenly.
If it doesn't, we tell MUSCLE that we've encountered an error (you can do this
either from the root process, or from all processes simultaneously), and raise
an exception. This example is configured with a 100-cell long grid and two
MPI processes, so it'll work well.

Next, we distribute the received information among the processes:

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            MPI.COMM_WORLD.Bcast(U_size)
            U = np.zeros([U_size[0]])

            MPI.COMM_WORLD.Scatter(U_all, U, ROOT_RANK)
            t_cur = MPI.COMM_WORLD.bcast(t_cur, ROOT_RANK)
            t_end = MPI.COMM_WORLD.bcast(t_end, ROOT_RANK)

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            MPI_Bcast(&U_size, 1, MPI_INT, root_rank, MPI_COMM_WORLD);
            U.resize(U_size);
            MPI_Scatter(U_all.data(), U_size, MPI_DOUBLE,
                        U.data(), U_size, MPI_DOUBLE,
                        root_rank, MPI_COMM_WORLD);

            MPI_Bcast(&t_cur, 1, MPI_DOUBLE, root_rank, MPI_COMM_WORLD);
            MPI_Bcast(&t_end, 1, MPI_DOUBLE, root_rank, MPI_COMM_WORLD);

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            call MPI_Bcast(U_size, 1, MPI_INT, root_rank, MPI_COMM_WORLD, ierr)
            allocate (U(U_size))
            call MPI_Scatter(U_all, U_size, MPI_DOUBLE,  &
                             U, U_size, MPI_DOUBLE,      &
                             root_rank, MPI_COMM_WORLD, ierr)

            call MPI_Bcast(t_cur, 1, MPI_DOUBLE, root_rank, MPI_COMM_WORLD, ierr)
            call MPI_Bcast(t_end, 1, MPI_DOUBLE, root_rank, MPI_COMM_WORLD, ierr)


This is fairly standard MPI code. First, we broadcast the size of the
per-process state. This is necessary, because it's derived from the received
message, and we only received it in the root process. Next, we make some space
in ``U`` for the new state information, and then we scatter ``U_all`` to the
``U`` vectors in the processes. The current time and end time are also derived
from the received message, so they need to be broadcast as well.

Next is the state update loop, which is completely unchanged. Each process
processes its part of the state, and since the reaction in a grid cell is not
affected by anything outside of that grid cell, we don't need to do any
communication. We could of course if this were e.g. the diffusion model, and we
needed to send data to the neighbours. That's not MUSCLE-related though, so we
refer to an MPI tutorial for more information on how to do that.

Sending messages
````````````````

Finally, once we're done iterating, we need to send out the final state:

.. tabs::

    .. group-tab:: Python

        .. code-block:: python
            :caption: Python

            # O_F
            U_all_list = MPI.COMM_WORLD.gather(U)
            if rank == ROOT_RANK:
                U_all = np.concat(cast(list, U_all_list))
                instance.send('final_state', Message(t_cur, data=Grid(U_all, ['x'])))

    .. group-tab:: C++

        .. code-block:: cpp
            :caption: C++

            // O_F
            MPI_Gather(U.data(), U_size, MPI_DOUBLE,
                       U_all.data(), U_size, MPI_DOUBLE,
                       root_rank, MPI_COMM_WORLD);

            if (rank == 0) {
                auto result = Data::nils(U_all.size());
                for (int i = 0; i < U_all.size(); ++i)
                    result[i] = U_all[i];
                instance.send("final_state", Message(t_cur, result));
            }

    .. group-tab:: Fortran

        .. code-block:: fortran
            :caption: Fortran

            ! O_F
            call MPI_Gather(U, U_size, MPI_DOUBLE,       &
                            U_all, U_size, MPI_DOUBLE,   &
                            root_rank, MPI_COMM_WORLD, ierr)

            if (rank == root_rank) then
                sdata = LIBMUSCLE_Data_create_grid(U_all, 'x')
                smsg = LIBMUSCLE_Message(t_cur, sdata)
                call instance%send('final_state', smsg)

                call LIBMUSCLE_Message_free(smsg)
                call LIBMUSCLE_Data_free(sdata)
                deallocate (U_all)
            end if


The ``send()`` function can be called either from the root process only, or from
all processes. In the latter case, it will simply do something only in the root
process, and return immediately in all other processes. This sometimes gives
cleaner code though, which is why it's an option.

In this case, we're going to do the sending only in the root process. We first
use a gather operation in all processes to collect the data from the local ``U``
variables into the root's ``U_all``. Then, we convert it into a ``Data`` object
and send it as before, but only in the root process.

MPI Initialisation
``````````````````

MPI requires initialisation and finalisation. In Python with ``mpi4py``, this
is done automatically. For C++ we do in the main function:

.. code-block:: cpp

    int main(int argc, char * argv[]) {
        MPI_Init(&argc, &argv);
        reaction(argc, argv);
        MPI_Finalize();
        return EXIT_SUCCESS;
    }


In the Fortran version of the example, it's in the main program with the rest
of the code.

Note that ``MPI_Init()`` must have been called before a MUSCLE ``Instance`` is
created, since the ``Instance`` constructor will make MPI calls. The ordering of
``MPI_Finalize()`` is less strict, but for symmetry we free the ``Instance``
first in the Fortran version. In C++, the ``Instance`` object is freed
automatically at the end of the ``reaction()`` function.


Using MPI in your own code
--------------------------

In Python, MPI support is included in the ``libmuscle`` library, but it needs
additional dependencies to be used. If you install MUSCLE3 with ``pip install
muscle3[mpi]`` then you'll get those automatically. You can use the same name
in your package dependencies too. You will also need an MPI library compatible
with ``mpi4py`` installed on your system.

In C++ and Fortran, you need to build ``libmuscle`` with MPI support, which
will happen automatically if you have an MPI library with development headers
installed when compiling. You will then get two additional libraries named
``libmuscle_mpi`` and ``libmuscle_mpi_fortran`` which contain MPI support.

To use them, you need to compile with ``-DMUSCLE_ENABLE_MPI`` added to your
compiler flags, and then link against the MPI version of the library. If you
use pkg-config to get the flags, use ``libmuscle_mpi`` as the package name
instead of ``libmuscle`` to get the right flags automatically.
