#pragma once

#ifdef MUSCLE_ENABLE_MPI
#include <mpi.h>
#endif

#include <libmuscle/mpp_client.hpp>
#include <libmuscle/mpp_server.hpp>
#include <libmuscle/namespace.hpp>
#include <libmuscle/util.hpp>

#include <ymmsl/ymmsl.hpp>


namespace libmuscle { namespace _MUSCLE_IMPL_NS {

/* Dummy MPI declarations for when we don't have MPI.
 *
 * These help to share as much code as possible between the MPI and non-MPI libraries.
 */
#ifndef MUSCLE_ENABLE_MPI

typedef int MPI_Comm;

extern const MPI_Comm MPI_COMM_WORLD;

#endif


/** Helper for errors and MPI.
 *
 * When running with MPI, we sometimes do things only on the root process. If a
 * fatal error occurs in that case, then we need to propagate at least the fact that
 * it happened to the other processes so that we can shut down cleanly. This is a
 * helper for that.
 */
class Error {
    public:
        /* Create an Error representing success.
         */
        Error();

        /* Create an Error from the given exception object.
         *
         * The exception must be either std::logic_error or std::runtime_error.
         *
         * @param exc Exception to represent.
         */
        Error(std::exception const & exc);

        /* Broadcast the error to all MPI processes.
         *
         * There's no way to broadcast the message, as it will only get logged on the
         * root anyway.
         *
         * @param comm Communicator to broadcast on.
         * @param root Rank of the process holding the value.
         */
        void bcast(MPI_Comm & comm, int root = 0) const;

        /* Returns whether this object represents an error condition.
         *
         * @return True iff there was an error.
         */
        bool is_error() const;

        /* Returns the error message.
         *
         * @return The stored error message.
         */
        std::string const & get_message() const;

        /* Throw an exception equivalent to the one passed to the constructor.
         *
         * If this object represents success, then this function does nothing.
         */
        void throw_if_error() const;

    private:
        /* Type of exception this represents
         *
         * 0 = success, 1 = std::logic_error, 2 = std::runtime_error.
         *
         * Not using an enum here (or an exception object) because MPI doesn't
         * understand them, so we cannot broadcast them.
         */
        int type_;

        /* Description of the problem
         *
         * This is non-empty only on the root process and if type is not 0.
         */
        std::string message_;
};


/* Helper class for MPI support.
 *
 * Instance needs to do some extra things if we're in an MPI parallel program, and
 * inlining those makes the code messy, especially as there's usually two separate code
 * paths for with and without MPI. So they're factored out into this helper class to
 * help keep things clean.
 */
class MPIHelper {
    public:
        /* Create an MPIHelper. */
        MPIHelper(MPI_Comm const & communicator, int root);

        /* Return true if we're the root or only process. */
        bool is_root() const;

        /* Assert that this is the root process. */
        void assert_is_root() const;

        /* Broadcast a settings object. */
        void bcast_settings(::ymmsl::Settings & settings);

        /* Broadcast an error. */
        void bcast_error(Error & error);

        /* Broadcast reuse state. */
        void bcast_reuse_state(bool & do_reuse, bool & do_resume, bool & do_init);

        /* Broadcast whether to save a snapshot. */
        void bcast_should_save(bool & should_save);

        /* Wait/signal TCP barrier. */
        void barrier();

        /* Free resources. */
        void shutdown();

    private:
        MPI_Comm comm_;
        int root_;

        std::unique_ptr<MPPServer> server_;
        std::unique_ptr<MPPClient> client_;
};

} }

