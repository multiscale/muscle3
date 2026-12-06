#include <libmuscle/mpi_helper.hpp>

#include <cassert>
#include <memory>
#include <sstream>
#include <string>

#ifdef MUSCLE_ENABLE_MPI
#include <mpi.h>
#endif

#include <msgpack.hpp>
#include <libmuscle/mcp/data_pack.hpp>


using ::ymmsl::Settings;


namespace libmuscle { namespace _MUSCLE_IMPL_NS {

#ifndef MUSCLE_ENABLE_MPI

const MPI_Comm MPI_COMM_WORLD = -1;

#endif


Error::Error() : type_(0), message_() {}

Error::Error(std::exception const & exc) {
    type_ = 0;
    if (dynamic_cast<std::logic_error const *>(&exc)) type_ = 1;
    if (dynamic_cast<std::runtime_error const *>(&exc)) type_ = 2;
    message_ = exc.what();

    if (type_ == 0) {
        type_ = 1;
        message_ = std::string("Invalid exception type ") + typeid(exc).name() +
            " passed to Error, original error was: " + message_;
    }
}

void Error::bcast(MPI_Comm & comm, int root) const {
#ifdef MUSCLE_ENABLE_MPI
    MPI_Bcast(const_cast<int *>(&type_), 1, MPI_INT, root, comm);
#endif
}

bool Error::is_error() const {
    return type_ != 0;
}

std::string const & Error::get_message() const {
    return message_;
}

void Error::throw_if_error() const {
    if (type_ == 0) return;
    if (type_ == 1) throw std::logic_error(message_);
    if (type_ == 2) throw std::runtime_error(message_);
}


MPIHelper::MPIHelper(MPI_Comm const & communicator, int root)
    : root_(root)
{
#ifdef MUSCLE_ENABLE_MPI
    MPI_Comm_dup(communicator, &comm_);

    if (is_root()) {
        server_ = std::make_unique<MPPServer>();

        std::string addr = server_->get_locations().front();
        int addr_size = addr.size();
        MPI_Bcast(&addr_size, 1, MPI_INT, root_, comm_);
        MPI_Bcast(&addr[0], addr_size, MPI_SIGNED_CHAR, root_, comm_);
    }
    else {
        int addr_size;
        MPI_Bcast(&addr_size, 1, MPI_INT, root_, comm_);
        std::string addr(addr_size, ' ');
        MPI_Bcast(&addr[0], addr_size, MPI_SIGNED_CHAR, root_, comm_);
        std::vector<std::string> addrs = {addr};
        client_ = std::make_unique<MPPClient>(addrs);
    }
#else
    // superfluous, but at least it's initialised
    comm_ = communicator;
#endif
}


bool MPIHelper::is_root() const {
#ifdef MUSCLE_ENABLE_MPI
    int rank;
    MPI_Comm_rank(comm_, &rank);
    return rank == root_;
#else
    return true;
#endif
}


void MPIHelper::assert_is_root() const {
#ifdef MUSCLE_ENABLE_MPI
    int rank;
    MPI_Comm_rank(comm_, &rank);
    assert(rank == root_);
#endif
}


void MPIHelper::bcast_settings(Settings & settings) {
#ifdef MUSCLE_ENABLE_MPI
    if (is_root()) {
        auto sbase_data = Data(settings);
        msgpack::sbuffer sbuf;
        msgpack::pack(sbuf, sbase_data);
        int size = sbuf.size();
        MPI_Bcast(&size, 1, MPI_INT, root_, comm_);
        MPI_Bcast(sbuf.data(), size, MPI_CHAR, root_, comm_);
    }
    else {
        int size;
        MPI_Bcast(&size, 1, MPI_INT, root_, comm_);
        std::vector<char> buf(size);
        MPI_Bcast(&buf[0], size, MPI_CHAR, root_, comm_);
        auto zone = std::make_shared<msgpack::zone>();
        DataConstRef sbase_data = mcp::unpack_data(zone, &buf[0], size);
        settings = sbase_data.as<Settings>();
    }
#endif
}


void MPIHelper::bcast_error(Error & error) {
    error.bcast(comm_, root_);
}


void MPIHelper::bcast_reuse_state(bool & do_reuse, bool & do_resume, bool & do_init) {
#ifdef MUSCLE_ENABLE_MPI
    if (is_root()) {
        int do_reuse_mpi[3] = {do_reuse, do_resume, do_init};
        MPI_Bcast(do_reuse_mpi, 3, MPI_INT, root_, comm_);
    } else {
        int do_reuse_mpi[3];
        MPI_Bcast(do_reuse_mpi, 3, MPI_INT, root_, comm_);
        do_reuse = do_reuse_mpi[0];
        do_resume = do_reuse_mpi[1];
        do_init = do_reuse_mpi[2];
    }
#endif
}


void MPIHelper::bcast_should_save(bool & should_save) {
#ifdef MUSCLE_ENABLE_MPI
    if (is_root()) {
        int result_mpi = should_save;
        MPI_Bcast(&result_mpi, 1, MPI_INT, root_, comm_);
    } else {
        int result_mpi;
        MPI_Bcast(&result_mpi, 1, MPI_INT, root_, comm_);
        should_save = result_mpi;
    }
#endif
}


void MPIHelper::barrier() {
#ifdef MUSCLE_ENABLE_MPI
    int rank;
    MPI_Comm_rank(comm_, &rank);
    if (rank == root_) {
        int num_ranks;
        MPI_Comm_size(comm_, &num_ranks);
        for (int i = 0; i < num_ranks; ++i)
            if (i != root_) {
                std::ostringstream oss;
                oss << "rank[" << i << "]";
                std::vector<char> msg;
                server_->deposit(oss.str(), std::move(msg));
            }
    }
    else {
        std::ostringstream oss;
        oss << "rank[" << rank << "]";
        client_->receive(oss.str());
    }
#endif
}


void MPIHelper::shutdown() {
#ifdef MUSCLE_ENABLE_MPI
    if (is_root())
        server_->shutdown();
    else
        client_->close();
    MPI_Comm_free(&comm_);
#endif
}

} }

