add_library(board3_rc_io SHARED rc_io.c)
target_link_libraries(board3_rc_io PRIVATE hal)
set_property(TARGET hal PROPERTY POSITION_INDEPENDENT_CODE ON)
