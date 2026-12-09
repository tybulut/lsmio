include(CMakeFindDependencyMacro)
#
find_dependency(Threads)
find_dependency(fmt)
find_dependency(glog)
# Resolve MPI in this config's own scope so find_dependency's REQUIRED/QUIET
# propagation and its early-return-on-not-found behave correctly (a return()
# from an include()'d helper would not abort this config). Skip when the
# consumer already provides an MPI::MPI_CXX target, e.g. Cray compiler wrappers.
if(NOT TARGET MPI::MPI_CXX)
  find_dependency(MPI)
endif()
find_dependency(ADIOS2 2.11)
# lsmio_store links `tlx` PUBLIC by bare name and an installed header includes tlx,
# so import the target unless the consumer already defines one.
if(NOT TARGET tlx)
  find_dependency(tlx)
endif()
# A leveldb export that names `Snappy::snappy` requires that target before it loads;
# QUIET so a leveldb built without Snappy still loads, and guarded if already defined.
if(NOT TARGET Snappy::snappy)
  find_package(Snappy CONFIG QUIET)
endif()
find_dependency(leveldb)
find_dependency(RocksDB)
# An installed LevelDB built with Snappy names the bare library `snappy` in its link
# interface, which CMake would pass as -lsnappy with no search path. `Snappy::snappy`
# comes from the lookup above or from RocksDB's config; a `snappy` target standing for
# it makes that name resolve to the library's full path (cmake/PackageLevelDB.cmake does
# the same in a build of LSMIO itself).
if(TARGET Snappy::snappy AND NOT TARGET snappy)
  add_library(snappy INTERFACE IMPORTED)
  target_link_libraries(snappy INTERFACE Snappy::snappy)
endif()
#
# Include targets last so their missing-target checks see all imported dependencies.
include(${CMAKE_CURRENT_LIST_DIR}/lsmio-base-targets.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/lsmio-store-targets.cmake)
include(${CMAKE_CURRENT_LIST_DIR}/lsmio-posix-targets.cmake)
