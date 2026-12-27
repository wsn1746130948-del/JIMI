cmake_minimum_required(VERSION 3.22.1)
project(jimi_minimind LANGUAGES C CXX)

add_library(jimi_minimind SHARED local_question.cpp)
target_compile_features(jimi_minimind PRIVATE cxx_std_17)
target_compile_options(jimi_minimind PRIVATE -Wall -Wextra -fvisibility=hidden)
target_include_directories(jimi_minimind PRIVATE llama-b9878)
target_link_libraries(jimi_minimind PRIVATE dl)
