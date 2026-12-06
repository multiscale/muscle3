import logging
import os
import sys
import threading
from copy import copy
from enum import Flag, auto
from typing import Any, Literal, cast, overload

from ymmsl.v0_2 import Identifier, Operator, Port, Reference, Settings, SettingValue

from libmuscle.api_guard import APIGuard
from libmuscle.checkpoint_triggers import TriggerManager
from libmuscle.communicator import Communicator, FInitCacheType, Message, PortClosed
from libmuscle.communicator_state import CommunicatorState
from libmuscle.logging import LogLevel
from libmuscle.logging_handler import MuscleManagerHandler
from libmuscle.mmp_client import MMPClient
from libmuscle.mpi_helper import MPIHelper
from libmuscle.port_manager import PortManager
from libmuscle.profiler import Profiler
from libmuscle.profiling import ProfileEvent, ProfileEventType, ProfileTimestamp
from libmuscle.settings_manager import SettingsManager
from libmuscle.snapshot_manager import SnapshotManager
from libmuscle.util import extract_log_file_location

_logger = logging.getLogger(__name__)


# For internal use only. If its value is set in a thread, then Instances created in
# that thread take their name from it instead of from the command line or the
# environment, which are shared by all threads. This lets the implementation tester
# create several Instances with different names concurrently.
_thread_instance_name = threading.local()


class InstanceFlags(Flag):
    """Enumeration of properties that an instance may have.

    You may combine multiple flags using the bitwise OR operator `|`. For
    example:

    .. code-block:: python

        from libmuscle import (
                Instance, USES_CHECKPOINT_API, DONT_APPLY_OVERLAY)

        ports = ...
        flags = USES_CHECKPOINT_API | DONT_APPLY_OVERLAY
        instance = Instance(ports, flags)
    """

    DONT_APPLY_OVERLAY = auto()
    """Do not apply the received settings overlay during prereceive of F_INIT
    messages. If you're going to use :meth:`Instance.receive_with_settings` on
    your F_INIT ports, you need to set this flag when creating an
    :class:`Instance`.

    If you don't know what that means, do not specify this flag and everything
    will be fine. If it turns out that you did need to specify the flag, MUSCLE3
    will tell you about it in an error message and you can add it still.
    """

    USES_CHECKPOINT_API = auto()
    """Indicate that this instance supports checkpointing.

    You may not use any checkpointing API calls when this flag is not supplied.
    """

    KEEPS_NO_STATE_FOR_NEXT_USE = auto()
    """Indicate this instance does not carry state between iterations of the
    reuse loop. Specifying this flag is equivalent to
    :external:py:attr:`ymmsl.KeepsStateForNextUse.NO`.

    By default, (if neither :attr:`KEEPS_NO_STATE_FOR_NEXT_USE` nor
    :attr:`STATE_NOT_REQUIRED_FOR_NEXT_USE` are provided), the instance is assumed
    to keep state between reuses, and to require that state (equivalent to
    :external:py:attr:`ymmsl.KeepsStateForNextUse.NECESSARY`).
    """

    STATE_NOT_REQUIRED_FOR_NEXT_USE = auto()
    """Indicate this instance carries state between iterations of the
    reuse loop, however this state is not required for restarting.
    Specifying this flag is equivalent to
    :external:py:attr:`ymmsl.KeepsStateForNextUse.HELPFUL`.

    By default, (if neither :attr:`KEEPS_NO_STATE_FOR_NEXT_USE` nor
    :attr:`STATE_NOT_REQUIRED_FOR_NEXT_USE` are provided), the instance is assumed
    to keep state between reuses, and to require that state (equivalent to
    :external:py:attr:`ymmsl.KeepsStateForNextUse.NECESSARY`).
    """


_CHECKPOINT_SUPPORT_MASK = (
    InstanceFlags.USES_CHECKPOINT_API
    | InstanceFlags.KEEPS_NO_STATE_FOR_NEXT_USE
    | InstanceFlags.STATE_NOT_REQUIRED_FOR_NEXT_USE
)


_NO_INSTANCE_FLAGS = InstanceFlags(0)


class Instance:
    """Represents a component instance in a MUSCLE3 simulation.

    This class provides a low-level send/receive API for the instance
    to use.
    """

    def __init__(
        self,
        ports: dict[Operator, list[str]] | None = None,
        flags: InstanceFlags = _NO_INSTANCE_FLAGS,
        communicator: Any = None,
        root: int | None = None,
        *,
        mpi: bool = False,
    ) -> None:
        """Create an Instance.

        If you are using MPI, then you need to pass `mpi=True` to enable MPI support.
        With `mpi=False` (the default), MPI support will be disabled. If `mpi=True`,
        then `mpi4py` must be installed and used. Alternatively, passing a communicator
        and/or root process will automatically enable MPI.

        For MPI-based components, creating an Instance is a collective operation, so it
        must be done in all processes simultaneously, with the same communicator and the
        same root.

        Args:
            ports: A list of port names for each
                :external:py:class:`~ymmsl.Operator` of this component.
            flags: Indicate properties for this instance. See
                :py:class:`InstanceFlags` for a detailed description of possible
                flags.
            communicator: An mpi4py MPI communicator containing all processes in this
                instance (MPI only). Defaults to mpi4py.MPI.COMM_WORLD.
            root: The designated root process (MPI only).
            mpi: Whether to enable MPI support.
        """
        # Note that these are accessed by Muscle3, but otherwise private.
        self._name, self._index = self.__make_full_name()
        """Name and index of this instance."""

        self._instance_id = self._name + self._index
        """Full id of this instance."""

        self._mpi_helper = MPIHelper(mpi, communicator, root)
        """Helper object for MPI support."""

        self._first_run = True
        """Whether this is the first iteration of the reuse loop"""

        self._do_reuse: bool | None = None
        """Whether to enter the next iteration of the reuse loop.

        Possible values:
        - None: not yet pre-received
        - True: pre-received and a message was received
        - False: pre-received, but no messages available anymore
        """

        self._do_resume = False
        """Whether to resume on this iteration of the reuse loop"""

        self._do_init = True
        """Whether to do f_init on this iteration of the reuse loop"""

        self._f_init_cache: FInitCacheType = {}
        """Stores pre-received messages for f_init ports"""

        self.__is_shut_down = False
        """Whether we have shut down"""

        self._flags = InstanceFlags(flags)

        self._api_guard = APIGuard(
            InstanceFlags.USES_CHECKPOINT_API in self._flags, self._mpi_helper.is_root()
        )
        """Checks that the user uses the API correctly."""

        self._settings_manager = SettingsManager()
        """Settings for this instance."""

        error = None
        if self._mpi_helper.is_root():
            mmp_location = self.__extract_manager_location()
            self.__manager = MMPClient(self._instance_id, mmp_location)
            """Client object for talking to the manager."""

            self.__set_up_logging()

            self._profiler = Profiler(self.__manager)
            """Profiler for this instance."""

            self._port_manager = PortManager(self._index, ports)
            """PortManager for this instance."""

            self._communicator = Communicator(
                self._name,
                self._index,
                self._port_manager,
                self._profiler,
                self.__manager,
            )
            """Communicator for this instance."""

            self._communicator_state: CommunicatorState | None = None
            """Stored communicator state for final snapshots.

            This allows us to store (and later restore) the communicator state before
            pre-receiving messages.
            """

            self._declared_ports = ports
            """Declared ports for this instance."""

            self._snapshot_manager = SnapshotManager(
                self._instance_id, self.__manager, self._communicator
            )
            """Resumes, loads and saves snapshots."""

            self._trigger_manager = TriggerManager()
            """Keeps track of checkpoints and triggers snapshots."""

            self._register()

            try:
                self._connect()
            except Exception as e:
                # This can happen when peers are not started in time in a pytest
                # context. In that case we still want to run more test cases without
                # threads lingering around, so we need to clean up (see below).
                error = e

            if not error:
                # Note: self._setup_checkpointing() needs to have the ports initialized
                # so it comes after self._connect()
                self._setup_checkpointing()
                # profiling needs settings, so comes after register_()
                self._setup_profiling()
                self._setup_receive_timeout()

        # logging needs settings, so comes after register_()
        self._set_local_log_level()
        self._set_remote_log_level()

        error = self._mpi_helper.bcast_error(error)
        if error:
            self.__shutdown()
            raise error

        self._settings_manager.base = self._mpi_helper.bcast_settings(
            self._settings_manager.base
        )

    def reuse_instance(self) -> bool:
        """Decide whether to run this instance again.

        In a multiscale simulation, instances get reused all the time.
        For example, in a macro-micro simulation, the micromodel does a
        complete run for every timestep of the macromodel. Rather than
        starting up a new instance of the micromodel, which could be
        expensive, we reuse a single instance many times.

        This may bring other advantages, such as faster convergence
        when starting from the previous final state, and in some
        cases may be necessary if micromodel state needs to be
        preserved from one macro timestep to the next.

        So in MUSCLE, submodels run in a *reuse loop*, which runs them
        over and over again until their work is done and they should be
        shut down. Whether to do another F_INIT, O_I, S, O_F cycle
        is decided by this method.

        This method must be called at the beginning of the reuse loop,
        i.e. before the F_INIT operator, and its return value should
        decide whether to enter that loop again.

        MPI-based components must execute the reuse loop in each process in
        parallel, and call this function at the top of the reuse loop in each
        process.

        Raises:
            RuntimeError:
                When implementing the checkpointing API, but libmuscle detected
                incorrect API calls. The description of the RuntimeError
                indicates which calls are incorrect or missing. For more
                information see the checkpointing API documentation in
                :meth:`resuming`, :meth:`load_snapshot`,
                :meth:`should_save_snapshot`, :meth:`save_snapshot`,
                :meth:`should_save_final_snapshot` and
                :meth:`save_final_snapshot`, or the checkpointing tutorial.
        """
        self._api_guard.verify_reuse_instance()

        error = None
        do_reuse = None  # never used, but we need it to exist later
        if self._mpi_helper.is_root():
            try:
                if (
                    self._first_run
                    and self._snapshot_manager.resuming_from_intermediate()
                ):
                    self._do_resume = True
                    self._do_init = False
                    do_reuse = True
                else:
                    if self._first_run and self._snapshot_manager.resuming_from_final():
                        self._do_resume = True
                        self._do_init = True
                        self._first_run = False
                        do_implicit_checkpoint = False
                    else:
                        self._do_resume = False
                        self._do_init = True
                        do_implicit_checkpoint = (
                            not self._first_run
                            and InstanceFlags.USES_CHECKPOINT_API not in self._flags
                            and (
                                InstanceFlags.STATE_NOT_REQUIRED_FOR_NEXT_USE
                                in self._flags
                                or InstanceFlags.KEEPS_NO_STATE_FOR_NEXT_USE
                                in self._flags
                            )
                        )

                    if self._do_reuse is not None:
                        # thank you, should_save_final_snapshot, for running this
                        # already
                        do_reuse = self._do_reuse
                        self._do_reuse = None
                    else:
                        has_messages = self._pre_receive()
                        # Without F_INIT ports there is nothing to wait for, so run
                        # once.
                        do_reuse = has_messages or (
                            self._first_run
                            and not self._port_manager.has_f_init_connections()
                        )

                    if do_implicit_checkpoint:
                        if self._trigger_manager.should_save_final_snapshot(
                            do_reuse, self.__f_init_max_timestamp
                        ):
                            # store a None instead of a Message
                            self._save_snapshot(None, True, self.__f_init_max_timestamp)
            except Exception as e:
                error = e

        self._mpi_helper.barrier()

        error = self._mpi_helper.bcast_error(error)
        if error is not None:
            raise error

        do_reuse, self._do_resume, self._do_init = self._mpi_helper.bcast_reuse_state(
            do_reuse, self._do_resume, self._do_init
        )
        assert do_reuse is not None

        self._settings_manager.overlay = self._mpi_helper.bcast_settings(
            self._settings_manager.overlay
        )

        self._communicator_state = None
        self._first_run = False
        if not do_reuse:
            self.__shutdown()

        self._api_guard.reuse_instance_done(do_reuse)
        return do_reuse

    def error_shutdown(self, message: str) -> None:
        """Logs an error and shuts down the Instance.

        If you detect that something is wrong (invalid input, invalid
        settings, simulation diverged, or anything else really), you
        should call this method before calling exit() or raising
        an exception that you don't expect to catch.

        If you do so, the Instance will tell the rest of the simulation
        that it encountered an error and will shut down. That makes it
        easier to debug the situation (the message will be logged), and
        it reduces the chance that other parts of the simulation will
        sit around waiting forever for a message that this instance was
        supposed to send.

        MPI-based implementations should call this function in all processes,
        but calling it only in the root process (as passed to the constructor)
        will work.

        Args:
            message: An error message describing the problem.
        """
        self.__shutdown(message)

    def list_settings(self) -> list[str]:
        """list settings by name.

        This function returns a list of names of the available settings.

        MPI-based components may call this function at any time within the
        reuse loop, in any or all processes, simultaneously or not.

        Return:
            A list of setting names.
        """
        return self._settings_manager.list_settings(self._instance_id)

    @overload
    def get_setting(
        self, name: str, typ: Literal["str"], *, default: str | None = None
    ) -> str: ...

    @overload
    def get_setting(
        self, name: str, typ: Literal["int"], *, default: int | None = None
    ) -> int: ...

    @overload
    def get_setting(
        self, name: str, typ: Literal["float"], *, default: float | None = None
    ) -> float: ...

    @overload
    def get_setting(
        self, name: str, typ: Literal["bool"], *, default: bool | None = None
    ) -> bool: ...

    @overload
    def get_setting(
        self, name: str, typ: Literal["[int]"], *, default: list[int] | None = None
    ) -> list[int]: ...

    @overload
    def get_setting(
        self,
        name: str,
        typ: Literal["[float]"],
        *,
        default: list[float] | None = None,
    ) -> list[float]: ...

    @overload
    def get_setting(
        self,
        name: str,
        typ: Literal["[[float]]"],
        *,
        default: list[list[float]] | None = None,
    ) -> list[list[float]]: ...

    @overload
    def get_setting(
        self, name: str, typ: None = None, *, default: SettingValue | None = None
    ) -> SettingValue: ...

    def get_setting(
        self,
        name: str,
        typ: str | None = None,
        *,
        default: SettingValue | None = None,
    ) -> SettingValue:
        """Returns the value of a model setting.

        MPI-based components may call this function at any time within the
        reuse loop, in any or all processes, simultaneously or not.

        Args:
            name: The name of the setting, without any instance
                    prefix.
            typ: The expected type of the value. If the value does
                    not match this type, a TypeError will be raised.
                    If not specified, any of the supported types
                    will be accepted, and you'll have to figure out
                    what you got yourself.
            default: A default value to return if this setting is not
                    set. If not provided and the setting is not set,
                    a KeyError will be raised.

                    Valid values are ``str``, ``bool``, ``int``, ``float``, ``[int]`` (a
                    list of ints), ``[float]`` (a list of floats), and ``[[float]]`` (a
                    list of lists of floats).
        Raises:
            KeyError: If no value was set for this setting and no
                    default was provided.
            TypeError: If the type of the setting's value was not
                    as expected.
        """
        try:
            return self._settings_manager.get_setting(
                self._instance_id, Reference(name), typ
            )
        except KeyError:
            if default is not None:
                return default
            raise

    def list_ports(self) -> dict[Operator, list[str]]:
        """Returns a description of the ports that this Instance has.

        Note that the result has almost the same format as the port
        declarations you pass when making an Instance. The only
        difference is that the port names never have `[]` at the end,
        even if the port is a vector port.

        MPI-based components may call this function only in the root process.

        Returns:
            A dictionary, indexed by :external:py:class:`~ymmsl.Operator`,
            containing lists of port names. Operators with no associated ports
            are not included.
        """
        if self._mpi_helper.is_root():
            return self._port_manager.list_ports()
        else:
            raise RuntimeError(
                "list_ports can only be called from the MPI root process"
            )

    def is_connected(self, port: str) -> bool:
        """Returns whether the given port is connected.

        MPI-based components may call this function only in the root process.

        Args:
            port: The name of the port to inspect.

        Returns:
            True if there is a conduit attached to this port, False
            if not.
        """
        if self._mpi_helper.is_root():
            return self._port_manager.get_port(port).is_connected()
        else:
            raise RuntimeError(
                "is_connected can only be called from the MPI root process"
            )

    def is_vector_port(self, port: str) -> bool:
        """Returns whether a port is a vector or scalar port

        If a port has been declared to be a vector port (i.e. the
        name passed when creating this Instance had '[]' at the
        end), then you can pass a 'slot' argument when sending or
        receiving. It's like the port is a vector of slots on which
        you can send or receive messages.

        This function returns True if the given port is a vector
        port, and False if it is a scalar port.

        MPI-based components may call this function only in the root process.

        Args:
            port: The port to check this property of.
        """
        if self._mpi_helper.is_root():
            return self._port_manager.get_port(port).is_vector()
        else:
            raise RuntimeError(
                "is_vector_port can only be called from the MPI root process"
            )

    def is_resizable(self, port: str) -> bool:
        """Returns whether the given port is resizable.

        Scalar ports are never resizable. Whether a vector port is
        resizable depends on what it is connected to.

        MPI-based components may call this function only in the root process.

        Args:
            port: Name of the port to inspect.

        Returns:
            True if the port can be resized.
        """
        if self._mpi_helper.is_root():
            return self._port_manager.get_port(port).is_resizable()
        else:
            raise RuntimeError(
                "is_resizable can only be called from the MPI root process"
            )

    def get_port_length(self, port: str) -> int:
        """Returns the current length of the port.

        MPI-based components may call this function only in the root process.

        Args:
            port: The name of the port to measure.

        Raises:
            RuntimeError: If this is a scalar port.
        """
        if self._mpi_helper.is_root():
            return self._port_manager.get_port(port).get_length()
        else:
            raise RuntimeError(
                "get_port_length can only be called from the MPI root process"
            )

    def set_port_length(self, port: str, length: int) -> None:
        """Resizes the port to the given length.

        You should check whether the port is resizable using
        :meth:`is_resizable()` first; whether it is depends on how this
        component is wired up, so you should check.

        MPI-based components may call this function only in the root process.

        Args:
            port: Name of the port to resize.
            length: The new length.

        Raises:
            RuntimeError: If the port is not resizable.
        """
        if self._mpi_helper.is_root():
            self._port_manager.get_port(port).set_length(length)
        else:
            raise RuntimeError(
                "set_port_length can only be called from the MPI root process"
            )

    def send(self, port_name: str, message: Message, slot: int | None = None) -> None:
        """Send a message to the outside world.

        Sending is non-blocking, a copy of the message will be made
        and stored in memory until the receiver is ready to receive it.

        MPI-based components may call this function either in all processes, or
        only in the root process. In both cases, the message given by the root
        process will be sent, the others ignored. You may want to do a gather
        operation first to collect all the information that is to be sent in
        the root process.

        Args:
            port_name: The port on which this message is to be sent.
            message: The message to be sent.
            slot: The slot to send the message on, if any.
        """
        # This may be called either on all ranks or only on the root, so we don't catch
        # and broadcast errors. If there's a problem, we'll throw in the root process
        # only and then either the user catches it, or more likely the program crashes
        # and mpirun cleans up the other ranks.

        if self._mpi_helper.is_root():
            self.__check_port(port_name, slot, True)
            if message.settings is None:
                message = copy(message)
                message.settings = self._settings_manager.overlay
                self._communicator.send_message(port_name, message, slot)
            else:
                self._communicator.send_message(port_name, message, slot)

    def receive(
        self,
        port_name: str,
        slot: int | None = None,
        default: Message | None = None,
    ) -> Message:
        """Receive a message from the outside world.

        Receiving is a blocking operation. This function will contact
        the sender, wait for a message to be available, and receive and
        return it.

        If the port you are receiving on is not connected, the default
        value you specified will be returned exactly as you passed it.
        If you didn't specify a default value (e.g. because there is no
        reasonable default, you really need the outside input) and the
        port is not connected, you'll get a RuntimeError.

        MPI-based components must call this function in all processes
        simultaneously. The received message will be returned in the root
        process, all other processes will receive a dummy message. It is
        therefore up to the model code to scatter or broadcast the received
        message to the non-root processes, if necessary.

        Args:
            port_name: The endpoint on which a message is to be
                    received.
            slot: The slot to receive the message on, if any.
            default: A default value to return if this port is not
                    connected.

        Returns:
            The received message. The settings attribute of the
            received message will be None.

        Raises:
            RuntimeError: If the given port is not connected and no
                    default value was given.
        """
        return self.__receive_message(port_name, slot, default, False)

    def receive_with_settings(
        self,
        port_name: str,
        slot: int | None = None,
        default: Message | None = None,
    ) -> Message:
        """Receive a message with attached settings overlay.

        This function should not be used in submodels. It is intended
        for use by special component that are ensemble-aware and
        have to pass on overlay settings explicitly.

        Receiving is a blocking operation. This function will contact
        the sender, wait for a message to be available, and receive and
        return it.

        If the port you are receiving on is not connected, the default
        value you specified will be returned exactly as you passed it.
        If you didn't specify a default value (e.g. because there is no
        reasonable default, and you really need the outside input) and
        the port is not connected, then you'll get a RuntimeError.

        MPI-based components must call this function in all processes
        simultaneously. The received message will be returned in the root
        process, all other processes will receive a dummy message. It is
        therefore up to the model code to scatter or broadcast the received
        message to the non-root processes, if necessary.

        Args:
            port_name: The endpoint on which a message is to be
                    received.
            slot: The slot to receive the message on, if any.
            default: A default value to return if this port is not
                    connected.

        Returns:
            The received message. The settings attribute will
            contain the received Settings, and will not be None.

        Raises:
            RuntimeError: If the given port is not connected and no
                    default value was given.
        """
        return self.__receive_message(port_name, slot, default, True)

    def resuming(self) -> bool:
        """Check if this instance is resuming from a snapshot.

        Must be used by submodels that implement the checkpointing API. You'll
        get a RuntimeError when not calling this method in an iteration of the
        reuse loop.

        This method returns True for the first iteration of the reuse loop after
        resuming from a previously taken snapshot. When resuming from a
        snapshot, the submodel must load its state from the snapshot as returned
        by :meth:`load_snapshot`.

        MPI-based components must  call this function in all processes simultaneously.

        Returns:
            True iff the submodel must resume from a snapshot.
        """
        self._api_guard.verify_resuming()
        self._api_guard.resuming_done(self._do_resume)
        return self._do_resume

    def should_init(self) -> bool:
        """Check if this instance should initialize.

        Must be used by submodels that implement the checkpointing API.

        When resuming from a previous snapshot, instances need not always
        execute the F_INIT phase of the submodel execution loop. Use this method
        before attempting to receive data on F_INIT ports.

        MPI-based components must call this function in all processes simultaneously.

        Returns:
            True if the submodel must execute the F_INIT step, False otherwise.
        """
        self._api_guard.verify_should_init()
        self._api_guard.should_init_done()
        return self._do_init

    def load_snapshot(self) -> Message:
        """Load a snapshot.

        Must only be called when :meth:`resuming` returns True.

        MPI-based components may only call this from the root process. After
        getting the data, you will want to scatter or broadcast it to the other
        processes, if necessary.

        Returns:
            Message object containing the state as saved in a previous run
            through :meth:`save_snapshot` or :meth:`save_final_snapshot`.

        Raises:
            RuntimeError: if not resuming from a snapshot.
        """
        self._api_guard.verify_load_snapshot()
        result = self._snapshot_manager.load_snapshot()
        self._api_guard.load_snapshot_done()
        return result

    def should_save_snapshot(self, timestamp: float) -> bool:
        """Check if a snapshot should be saved after the S Operator of the
        submodel.

        This method checks if a snapshot should be saved right now, based on the
        provided timestamp and passed wallclock time.

        When this method returns True, the submodel must also save a snapshot
        through :meth:`save_snapshot`. A RuntimeError will be generated if this
        is not done.

        See also :meth:`should_save_final_snapshot` for the variant that must be
        called at the end of the reuse loop.

        MPI-based components must call this function in all processes simultaneously.

        Args:
            timestamp: current timestamp of the submodel.

        Returns:
            True iff a snapshot should be taken by the submodel according to the
            checkpoint rules provided in the ymmsl configuration.
        """
        self._api_guard.verify_should_save_snapshot()
        result = False
        if self._mpi_helper.is_root():
            result = self._trigger_manager.should_save_snapshot(timestamp)
        result = self._mpi_helper.bcast_should_save(result)
        self._api_guard.should_save_snapshot_done(result)
        return result

    def save_snapshot(self, message: Message) -> None:
        """Save a snapshot after the S Operator of the submodel.

        Before saving a snapshot, you should check using
        :meth:`should_save_snapshot` if a snapshot should be saved according to
        the checkpoint rules specified in the ymmsl configuration. You should
        use the same timestamp in the provided Message object as used to query
        `should_save_snapshot`.

        See also :meth:`save_final_snapshot` for the variant that must be called
        at the end of the reuse loop.

        MPI-based components may call this function only from the root process.
        You will want to gather the necessary data from the other processes
        first.

        Args:
            message: Message object that is saved as snapshot. The message
                timestamp attribute should be the same as passed to
                :meth:`should_save_snapshot`. The data attribute can be used to
                store the internal state of the submodel.
        """
        self._api_guard.verify_save_snapshot()
        if message is None:
            raise RuntimeError("Please specify a Message to save as snapshot.")
        self._save_snapshot(message, False)
        self._api_guard.save_snapshot_done()

    def should_save_final_snapshot(self) -> bool:
        """Check if a snapshot should be saved at the end of the reuse loop.

        This method checks if a snapshot should be saved at the end of the reuse
        loop. All your communication on O_F ports must be finished before calling
        this method, otherwise your simulation may deadlock.

        When this method returns True, the submodel must also save a snapshot
        through :meth:`save_final_snapshot`. A :class:`RuntimeError` will be
        generated if this is not done.

        See also :meth:`should_save_snapshot` for the variant that may be called
        inside of a time-integration loop of the submodel.

        MPI-based components must call this function in all processes simultaneously.

        .. note::
            This method will block until it can determine whether a final
            snapshot should be taken, because it must determine if this
            instance is reused.

        Returns:
            True iff a final snapshot should be taken by the submodel according
            to the checkpoint rules provided in the ymmsl configuration.
        """
        self._api_guard.verify_should_save_final_snapshot()

        result = False
        if self._mpi_helper.is_root():
            self._do_reuse = self._pre_receive()
            result = self._trigger_manager.should_save_final_snapshot(
                self._do_reuse, self.__f_init_max_timestamp
            )

        self._mpi_helper.barrier()
        result = self._mpi_helper.bcast_should_save(result)
        self._api_guard.should_save_final_snapshot_done(result)
        return result

    def save_final_snapshot(self, message: Message) -> None:
        """Save a snapshot at the end of the reuse loop.

        Before saving a snapshot, you should check using
        :meth:`should_save_final_snapshot` if a snapshot should be saved
        according to the checkpoint rules specified in the ymmsl configuration.

        See also :meth:`save_snapshot` for the variant that may be called after
        each S Operator of the submodel.

        MPI-based components may call this function only from the root process.
        You will want to gather the necessary data from the other processes
        first.

        Args:
            message: Message object that is saved as snapshot. The data
                attribute can be used to store the internal state of the
                submodel.
        """
        self._api_guard.verify_save_final_snapshot()
        if message is None:
            raise RuntimeError("Please specify a Message to save as snapshot.")
        self._save_snapshot(message, True, self.__f_init_max_timestamp)
        self._api_guard.save_final_snapshot_done()

    @property
    def __f_init_max_timestamp(self) -> float | None:
        """Return max timestamp of pre-received F_INIT messages"""
        return max((msg.timestamp for msg in self._f_init_cache.values()), default=None)

    def _register(self) -> None:
        """Register this instance with the manager."""
        self._mpi_helper.assert_is_root()
        register_event = ProfileEvent(ProfileEventType.REGISTER, ProfileTimestamp())
        locations = self._communicator.get_locations()
        port_list = self.__list_declared_ports()
        self.__manager.register_instance(locations, port_list)
        self._profiler.record_event(register_event)
        _logger.info("Registered with the manager")

    def _connect(self) -> None:
        """Connect this instance to the given peers / conduits."""
        self._mpi_helper.assert_is_root()
        connect_event = ProfileEvent(ProfileEventType.CONNECT, ProfileTimestamp())

        peer_info = self.__manager.request_peers()
        self._port_manager.connect_ports(peer_info)
        self._communicator.set_peer_info(peer_info)

        self._settings_manager.base = self.__manager.get_settings()

        self._profiler.record_event(connect_event)
        _logger.info("Received peer locations and base settings")

    def _deregister(self) -> None:
        """Deregister this instance from the manager."""
        self._mpi_helper.assert_is_root()
        # Make sure we record this even if profiling is disabled, so
        # that we always have register, connect and deregister at
        # least.
        self._profiler.set_level("all")

        deregister_event = ProfileEvent(ProfileEventType.DEREGISTER, ProfileTimestamp())
        # We need to finish the event right away, because we need to
        # submit it before deregistering, which is the last interaction
        # with the manager we'll have.
        self._profiler.record_event(deregister_event)

        # This is the last thing we'll profile, so flush messages
        self._profiler.shutdown()
        self.__manager.deregister_instance()

        # Remove handler, the manager may be gone at this point so we
        # cannot send it any more log messages.
        logging.getLogger().removeHandler(self._mmp_handler)
        _logger.info("Deregistered from the manager")

    def _setup_checkpointing(self) -> None:
        """Setup checkpointing."""
        self._mpi_helper.assert_is_root()
        checkpoint_info = self.__manager.get_checkpoint_info()

        elapsed_time, checkpoints = checkpoint_info[0:2]
        self._trigger_manager.set_checkpoint_info(elapsed_time, checkpoints)

        if checkpoints and not (self._flags & _CHECKPOINT_SUPPORT_MASK):
            err_msg = (
                "The workflow has requested checkpoints, but this instance"
                " does not support checkpointing. Please consult the"
                " MUSCLE3 checkpointing documentation how to add"
                " checkpointing support."
            )
            self.__shutdown(err_msg)
            raise RuntimeError(err_msg)

        resume_snapshot, snapshot_dir = checkpoint_info[2:4]
        saved_at = self._snapshot_manager.prepare_resume(resume_snapshot, snapshot_dir)
        # Resume settings overlay
        overlay = self._snapshot_manager.resume_overlay
        if overlay is not None:
            self._settings_manager.overlay = overlay

        if saved_at is not None:
            self._trigger_manager.update_checkpoints(saved_at)

    @staticmethod
    def __extract_manager_location() -> str:
        """Gets the manager network location from the command line.

        We use a --muscle-manager=<host:port> argument to tell the
        MUSCLE library how to connect to the manager. This function
        will extract this argument from the command line arguments,
        if it is present. If not, it will check the MUSCLE_MANAGER
        environment variable, and if that is not set, fall back to
        the default.

        Returns:
            A connection string, or None.
        """
        # Neither getopt, optparse, or argparse will let me pick out
        # just one option from the command line and ignore the rest.
        # So we do it by hand.
        prefix = "--muscle-manager="
        for arg in sys.argv[1:]:
            if arg.startswith(prefix):
                return arg[len(prefix) :]

        return os.environ.get("MUSCLE_MANAGER", "tcp:localhost:9000")

    def __set_up_logging(self) -> None:
        """Adds logging handlers for one or more instances.

        It also attaches a FileHandler which outputs to a local file named
        after the instance. This name can be overridden by the
        --muscle-log-file command line option.
        """
        self._mpi_helper.assert_is_root()
        id_str = str(self._instance_id)
        logfile = extract_log_file_location(f"muscle3.{id_str}.log")

        if logfile is not None:
            local_handler = logging.FileHandler(str(logfile), mode="w")
            formatter = logging.Formatter(
                "%(asctime)-15s: %(levelname)-7s %(name)s: %(message)s"
            )
            local_handler.setFormatter(formatter)
            logging.getLogger("libmuscle").addHandler(local_handler)
            logging.getLogger("ymmsl").addHandler(local_handler)

        self._mmp_handler = MuscleManagerHandler(
            id_str, logging.WARNING, self.__manager
        )
        logging.getLogger().addHandler(self._mmp_handler)

    def _setup_profiling(self) -> None:
        """Configures profiler with settings from settings."""
        self._mpi_helper.assert_is_root()
        try:
            profile_level_str = self.get_setting("muscle_profile_level", "str")
        except KeyError:
            profile_level_str = "all"

        if profile_level_str not in ("none", "all"):
            _logger.warning(
                "Invalid value for muscle_profile_level:"
                f' {profile_level_str}. Please specify "none" or "all".'
                ' Using default value "all".'
            )
            profile_level_str = "all"

        self._profiler.set_level(profile_level_str)

    def _setup_receive_timeout(self) -> None:
        """Configures receive timeout with settings from settings."""
        self._mpi_helper.assert_is_root()
        try:
            timeout = self.get_setting("muscle_deadlock_receive_timeout", "float")
            if 0 <= timeout < 0.1:
                _logger.info(
                    "Provided muscle_deadlock_receive_timeout (%f) was less than "
                    "the minimum of 0.1 seconds, setting it to 0.1.",
                    timeout,
                )
                timeout = 0.1
            self._communicator.set_receive_timeout(timeout)
        except KeyError:
            pass  # do nothing and keep the default
        _logger.debug(
            "Timeout on receiving messages set to %f",
            self._communicator._receive_timeout,
        )

    def _save_snapshot(
        self,
        message: Message | None,
        final: bool,
        f_init_max_timestamp: float | None = None,
    ) -> None:
        """Save a snapshot to disk and notify manager.

        Args:
            message: The data to save
            final: Whether this is a final snapshot or an intermediate
                one
            f_init_max_timestamp: Timestamp for final snapshots
        """
        self._mpi_helper.assert_is_root()
        if final:
            assert self._communicator_state is not None
            communicator_state = self._communicator_state
        else:
            assert self._communicator_state is None
            communicator_state = self._communicator.get_state()

        triggers = self._trigger_manager.get_triggers()
        walltime = self._trigger_manager.elapsed_walltime()
        timestamp = self._snapshot_manager.save_snapshot(
            message,
            final,
            triggers,
            walltime,
            f_init_max_timestamp,
            self._settings_manager.overlay,
            communicator_state,
        )
        self._trigger_manager.update_checkpoints(timestamp)

    def __receive_message(
        self,
        port_name: str,
        slot: int | None,
        default: Message | None,
        with_settings: bool,
    ) -> Message:
        """Receives a message on the given port.

        This implements receive and receive_with_settings, see the
        description of those.
        """
        result = Message(-1.0, data=None)
        error: Exception | None = None
        if self._mpi_helper.is_root():
            try:
                self.__check_port(port_name, slot, False, True)

                port = self._port_manager.get_port(port_name)
                if not port.is_connected():
                    if default is not None:
                        _logger.debug(
                            "No message received on port %s as it is not connected",
                            port_name,
                        )
                        result = default
                    else:
                        error = RuntimeError(
                            f'Tried to receive on port "{port_name}", which is'
                            " disconnected, and no default value was given. Either"
                            " specify a default, or connect a sending component to this"
                            " port."
                        )
                elif port.operator is Operator.F_INIT:
                    if (port_name, slot) in self._f_init_cache:
                        result = self._f_init_cache[(port_name, slot)]
                        del self._f_init_cache[(port_name, slot)]
                        if with_settings and result.settings is None:
                            error = RuntimeError(
                                "If you use receive_with_settings() on an F_INIT port,"
                                " then you have to set the flag"
                                " 'InstanceFlag.DONT_APPLY_OVERLAY' when creating the"
                                " Instance, otherwise the settings will already have"
                                " been applied by MUSCLE."
                            )
                    else:
                        error = RuntimeError(
                            f'Tried to receive twice on the same port "{port_name}",'
                            " that's' not possible. Did you forget to call"
                            " reuse_instance() in your reuse loop?"
                        )

                else:
                    try:
                        result = self._communicator.receive_s_message(port_name, slot)
                        if not with_settings:
                            self.__check_compatibility(port_name, result.settings)
                            result.settings = None
                    except PortClosed:
                        error = RuntimeError(
                            f"Port {port_name} was closed while trying to"
                            " receive on it, did the peer crash?"
                        )
            except Exception as e:
                error = e

        self._mpi_helper.barrier()
        self._shutdown_and_throw_if_error(error)

        return result

    def __make_full_name(self) -> tuple[Reference, list[int]]:
        """Returns instance name and index.

        This takes the instance name set for the current thread in
        _thread_instance_name or, if there is none, the argument
        to the --muscle-instance= command-line option or the MUSCLE_INSTANCE
        environment variable, and splits it into a component name and an index.
        """

        def split_reference(ref: Reference) -> tuple[Reference, list[int]]:
            index: list[int] = []
            i = 0
            while i < len(ref) and isinstance(ref[i], Identifier):
                i += 1
            name = ref[:i]

            while i < len(ref) and isinstance(ref[i], int):
                index.append(cast(int, ref[i]))
                i += 1

            return name, index

        thread_instance_name = getattr(_thread_instance_name, "value", None)
        if thread_instance_name is not None:
            return split_reference(Reference(thread_instance_name))

        # Neither getopt, optparse, or argparse will let me pick out
        # just one option from the command line and ignore the rest.
        # So we do it by hand.
        prefix_tag = "--muscle-instance="
        for arg in sys.argv[1:]:
            if arg.startswith(prefix_tag):
                prefix_str = arg[len(prefix_tag) :]
                prefix_ref = Reference(prefix_str)
                name, index = split_reference(prefix_ref)
                break
        else:
            if "MUSCLE_INSTANCE" in os.environ:
                prefix_ref = Reference(os.environ["MUSCLE_INSTANCE"])
                name, index = split_reference(prefix_ref)
            else:
                raise RuntimeError(
                    "A --muscle-instance command line argument or"
                    " MUSCLE_INSTANCE environment variable is required to"
                    " identify this instance. Please add one."
                )
        return name, index

    def __list_declared_ports(self) -> list[Port]:
        """Returns a list of declared ports.

        This returns a list of ymmsl.Port objects, which have only the
        name and the operator, not libmuscle.Port, which has more.
        """
        self._mpi_helper.assert_is_root()

        result = list()
        if self._declared_ports is not None:
            for operator, port_names in self._declared_ports.items():
                for name in port_names:
                    if name.endswith("[]"):
                        name = name[:-2]
                    result.append(Port(Identifier(name), operator))
        return result

    def __check_port(
        self,
        port_name: str,
        slot: int | None,
        is_send: bool,
        allow_slot_out_of_range: bool = False,
    ) -> None:
        self._mpi_helper.assert_is_root()

        if not self._port_manager.port_exists(port_name):
            err_msg = (
                f'Port "{port_name}" does not exist on "{self._name}". Please'
                " check the name and the list of ports you gave for"
                " this component."
            )
            self.__shutdown(err_msg)
            raise RuntimeError(err_msg)

        port = self._port_manager.get_port(port_name)
        if is_send:
            if not port.operator.allows_sending():
                err_msg = f'Port "{port_name}" does not allow sending messages.'
                self.__shutdown(err_msg)
                raise RuntimeError(err_msg)
        else:
            if not port.operator.allows_receiving():
                err_msg = f'Port "{port_name}" does not allow receiving messages.'
                self.__shutdown(err_msg)
                raise RuntimeError(err_msg)

        if port.is_vector() and slot is None:
            err_msg = f'Port "{port_name}" is a vector port, but no slot was given.'
            self.__shutdown(err_msg)
            raise RuntimeError(err_msg)
        if slot is not None:
            if not port.is_vector():
                err_msg = (
                    f'Port "{port_name}" is not a vector port, but a slot was'
                    " given. Please check your send call and your port"
                    " declarations"
                )
                self.__shutdown(err_msg)
                raise RuntimeError(err_msg)

            if port.is_connected():
                # This check needs to be revised for resizable instance sets
                if not (port.is_resizable() and allow_slot_out_of_range):
                    if port.get_length() <= slot:
                        err_msg = (
                            f"Tried to send or receive on slot {slot} of port"
                            f' "{port_name}", which has length {port.get_length()}.'
                            f" Please check your code and/or the multiplicities in"
                            f" the model description."
                        )
                        self.__shutdown(err_msg)
                        raise RuntimeError(err_msg)

    def _pre_receive(self) -> bool:
        """Pre-receives on all ports.

        Returns:
            True if new F_INIT messages were received.
        """
        self._mpi_helper.assert_is_root()

        self._communicator_state = self._communicator.get_state()
        sw_event = ProfileEvent(ProfileEventType.SHUTDOWN_WAIT, ProfileTimestamp())

        try:
            self._f_init_cache = self._communicator.pre_receive()
        except PortClosed:
            self._profiler.record_event(sw_event)
            self._f_init_cache.clear()
            return False
        except RuntimeError as exc:
            self.__shutdown(str(exc))
            raise
        has_messages = bool(self._f_init_cache)

        # Handle received settings
        if self._port_manager.settings_in_connected():
            self.__handle_receive_settings()
        else:
            self._settings_manager.overlay = Settings()
        # Overlay settings from received messages
        apply_overlay = InstanceFlags.DONT_APPLY_OVERLAY not in self._flags
        if apply_overlay:
            for (port_name, _), msg in self._f_init_cache.items():
                self.__apply_overlay(msg)
                self.__check_compatibility(port_name, msg.settings)
                msg.settings = None
        return has_messages

    def __handle_receive_settings(self) -> None:
        """Handle received settings on pre-received muscle_settings_in."""
        self._mpi_helper.assert_is_root()

        message = self._f_init_cache.pop(("muscle_settings_in", None))
        if not isinstance(message.data, Settings):
            err_msg = (
                f'"{self._instance_id}" received a message on'
                " muscle_settings_in that is not a Settings. It seems that your"
                " simulation is miswired or the sending instance is broken."
            )
            self.__shutdown(err_msg)
            raise RuntimeError(err_msg)

        settings = cast(Settings, message.settings).copy()
        for key, value in message.data.items():
            settings[key] = value
        self._settings_manager.overlay = settings

    def _set_remote_log_level(self) -> None:
        """Sets the remote log level.

        This is the minimum level a message must have to be sent to
        the manager. It gets this from the muscle_remote_log_level
        setting.

        Note that this also sets the global log level to this level
        if it is currently higher, otherwise we still get no output.
        """
        try:
            log_level_str = self.get_setting("muscle_remote_log_level", "str")
        except KeyError:
            # muscle_remote_log_level not set, do nothing and keep the default
            return

        try:
            log_level = LogLevel[log_level_str.upper()]
            if log_level == LogLevel.LOCAL:
                raise KeyError()

            py_level = log_level.as_python_level()
            self._mmp_handler.setLevel(py_level)
            if not logging.getLogger().isEnabledFor(py_level):
                logging.getLogger().setLevel(py_level)

        except KeyError:
            _logger.warning(
                f"muscle_remote_log_level is set to {log_level_str}, which is not a"
                " valid remote log level. Please use one of DEBUG, INFO, WARNING,"
                " ERROR, CRITICAL, or DISABLED"
            )
            return

    def _set_local_log_level(self) -> None:
        """Sets the local log level.

        This sets the local log level for libmuscle and ymmsl, from the
        muscle_local_log_level setting.
        """
        try:
            log_level_str = self.get_setting("muscle_local_log_level", "str")
        except KeyError:
            # muscle_remote_log_level not set, do nothing and keep the default
            return

        try:
            log_level = LogLevel[log_level_str.upper()]
        except KeyError:
            _logger.warning(
                f"muscle_local_log_level is set to {log_level_str}, which is not a"
                " valid log level. Please use one of DEBUG, INFO, WARNING, ERROR,"
                " CRITICAL, or DISABLED"
            )
            return

        py_level = log_level.as_python_level()
        logging.getLogger("libmuscle").setLevel(py_level)
        logging.getLogger("ymmsl").setLevel(py_level)

    def __apply_overlay(self, message: Message) -> None:
        """Sets local overlay if we don't already have one.

        Args:
            message: The message to apply the overlay from.
        """
        self._mpi_helper.assert_is_root()

        if len(self._settings_manager.overlay) == 0:
            if message.settings is not None:
                self._settings_manager.overlay = message.settings

    def __check_compatibility(self, port_name: str, overlay: Settings | None) -> None:
        """Checks whether a received overlay matches the current one.

        Args:
            port_name: Name of the port on which the overlay was
                    received.
            overlay: The received overlay.
        """
        self._mpi_helper.assert_is_root()

        if overlay is None:
            return
        if self._settings_manager.overlay != overlay:
            err_msg = (
                "Unexpectedly received data from a parallel universe on port"
                f' "{port_name}". My settings are'
                f' "{self._settings_manager.overlay}" and I received from a'
                f' universe with "{overlay}".'
            )
            self.__shutdown(err_msg)
            raise RuntimeError(err_msg)

    def __shutdown(self, message: str | None = None) -> None:
        """Shuts down simulation.

        This logs the given error message, if any, communicates to the
        peers that we're shutting down, and deregisters from the manager.
        """
        if not self.__is_shut_down:
            if self._mpi_helper.is_root():
                if message is not None:
                    _logger.critical(message)
                self._communicator.shutdown()
                self._deregister()
                self.__manager.close()

            self._mpi_helper.shutdown()
            self.__is_shut_down = True

    def _shutdown_and_throw_if_error(self, error: Exception | None) -> None:
        """Shut down and raise the error, if not None."""
        self._mpi_helper.bcast_error(error)
        if error is not None:
            self.__shutdown(str(error))
            raise error
