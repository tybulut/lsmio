# LevelDB Dependency: Snappy
find_package(Snappy 1.1 QUIET)
if (NOT Snappy_FOUND AND NOT TARGET snappy)
  include(FetchContent)
  set(FETCHCONTENT_QUIET FALSE)

  option(SNAPPY_BUILD_TESTS "Build tests" OFF)
  option(SNAPPY_BUILD_BENCHMARKS "Build benchmarks" OFF)
  FetchContent_Declare(
    snappy
    GIT_REPOSITORY https://github.com/google/snappy.git
    GIT_TAG        1.3.1
    GIT_SUBMODULES ""
    GIT_PROGRESS   TRUE
  )

  set(CMAKE_POLICY_VERSION_MINIMUM 3.5 CACHE STRING
      "Minimum CMake policy version for third-party deps with old cmake_minimum_required")
  FetchContent_MakeAvailable(snappy)
  unset(CMAKE_POLICY_VERSION_MINIMUM CACHE)
  if (NOT MSVC)
    target_compile_options(snappy PRIVATE -frtti)
  endif()
  add_library(Snappy::snappy ALIAS snappy)
elseif (TARGET Snappy::snappy AND NOT TARGET snappy)
  # An installed LevelDB built with Snappy exports the bare name `snappy` in its link interface,
  # which CMake would pass as -lsnappy with no search path. A global `snappy` target that stands
  # for the found Snappy package makes that name resolve to the library's full path in every
  # directory that links LevelDB (lib, test, benchmark).
  get_target_property(_lsmio_snappy_imported Snappy::snappy IMPORTED)
  if (_lsmio_snappy_imported)
    set_target_properties(Snappy::snappy PROPERTIES IMPORTED_GLOBAL TRUE)
  endif()
  add_library(snappy INTERFACE IMPORTED GLOBAL)
  target_link_libraries(snappy INTERFACE Snappy::snappy)
endif()

# LevelDB
find_package(leveldb 1.23 QUIET)
if (NOT leveldb_FOUND AND NOT TARGET leveldb)
  include(FetchContent)
  set(FETCHCONTENT_QUIET FALSE)


  # leveldb
  # Pre-set HAVE_SNAPPY so LevelDB's check_library_exists(snappy snappy_compress "" HAVE_SNAPPY)
  # does not disable Snappy when `snappy` comes from FetchContent and is not yet compiled at
  # configure time.
  set(HAVE_SNAPPY ON CACHE BOOL "Build LevelDB with Snappy")
  option(LEVELDB_BUILD_TESTS "Build tests" OFF)
  option(LEVELDB_BUILD_BENCHMARKS "Build benchmarks" OFF)
  FetchContent_Declare(
    leveldb
    GIT_REPOSITORY https://github.com/google/leveldb.git
    GIT_TAG        1.23
    GIT_SUBMODULES ""
    GIT_PROGRESS   TRUE
  )

  FetchContent_MakeAvailable(leveldb)
  # LevelDB appends -fno-rtti to CMAKE_CXX_FLAGS; target options come later on the compile
  # line, so -frtti wins (LevelDB's classes then have typeinfo for code that derives from them)
  if (NOT MSVC)
    target_compile_options(leveldb PRIVATE -frtti)
  endif()
  # LevelDB adds Clang-only warning flags (-Werror -Wthread-safety) to its usage
  # requirements; keep them for this build, not in the export for consumers on other compilers.
  get_target_property(_lsmio_leveldb_compile_opts leveldb INTERFACE_COMPILE_OPTIONS)
  if (_lsmio_leveldb_compile_opts)
    set(_lsmio_leveldb_build_opts "")
    foreach (_lsmio_opt IN LISTS _lsmio_leveldb_compile_opts)
      list(APPEND _lsmio_leveldb_build_opts "$<BUILD_INTERFACE:${_lsmio_opt}>")
    endforeach()
    set_target_properties(leveldb PROPERTIES INTERFACE_COMPILE_OPTIONS "${_lsmio_leveldb_build_opts}")
  endif()
  add_library(leveldb::leveldb ALIAS leveldb)
endif()

