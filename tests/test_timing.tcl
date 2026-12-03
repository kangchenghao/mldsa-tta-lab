# tclsh tests/test_timing.tcl -- test report acceptance without a Vivado install.
source [file join [file dirname [info script]] .. vivado timing.tcl]

# Scores here are synthetic. No FPGA measurements are produced by this test.
proc routed_fixture {mode} {
    set m [dict create fully_routed 1 route_errors 0 drc_errors 0 drc_critical_warnings 0]
    foreach key {setup_slack_ns hold_slack_ns reg_to_reg_setup_ns reg_to_reg_hold_ns
                 input_to_reg_setup_ns input_to_reg_hold_ns reg_to_output_setup_ns
                 reg_to_output_hold_ns pulse_width_slack_ns} {dict set m $key 1.0}
    foreach {name width} {load_addr 13 cfg_addr 8 out_read_addr 13} {
        if {$name eq "cfg_addr" && $mode eq "dedicated"} {continue}
        dict set m ${name}_bits_expected $width
        dict set m ${name}_bits_timed_in_core $width
        foreach kind {setup hold} {
            foreach prefix [list ${name}_target ${name}_all outer_${name}] {
                dict set m ${prefix}_${kind}_ns 1.0
            }
        }
    }
    return $m
}

proc expect {label actual wanted} {
    if {$actual ne $wanted} {error "$label: got '$actual', expected '$wanted'"}
    incr ::checks
}

proc classify {label m mode coverage groups whole addresses} {
    set result [::matrix_sta::verdict $m $mode $coverage $groups]
    expect "$label (whole, addresses)" \
        [list [dict get $result status] [dict get $result parent_address_paths]] [list $whole $addresses]
}

set checks 0
set coverage {}
foreach key $::matrix_sta::coverage_keys {dict set coverage $key 0}
foreach mode {dedicated tta} {
    set m [routed_fixture $mode]
    classify "complete $mode" $m $mode $coverage {} MET MET
    foreach {field value} {fully_routed 0 route_errors 1} {
        classify "$mode $field" [dict replace $m $field $value] $mode $coverage {} REVIEW_REQUIRED REVIEW_REQUIRED
    }
    classify "outer hold only" [dict replace $m outer_load_addr_hold_ns -1.2 hold_slack_ns -1.2] \
        $mode $coverage {} NOT_MET MET
    classify "missing launch bit" [dict replace $m load_addr_bits_timed_in_core 12] \
        $mode $coverage {} REVIEW_REQUIRED REVIEW_REQUIRED
    classify "unmeasured RAM hold" [dict replace $m out_read_addr_target_hold_ns NA] \
        $mode $coverage {} REVIEW_REQUIRED REVIEW_REQUIRED
    classify "internal hold" [dict replace $m load_addr_all_hold_ns -0.1] $mode $coverage {} NOT_MET NOT_MET
    classify "unparsed coverage" $m $mode [dict replace $coverage no_clock UNPARSED] {} REVIEW_REQUIRED MET
    classify "missing coverage" $m $mode [dict remove $coverage no_output_delay] {} REVIEW_REQUIRED MET
    classify "missing unconstrained path table" $m $mode $coverage UNPARSED REVIEW_REQUIRED MET
    classify "unconstrained path group" $m $mode $coverage {{(none) core_clk}} REVIEW_REQUIRED MET
}
classify "missing TTA program write path" [dict replace [routed_fixture tta] cfg_addr_target_setup_ns NA] \
    tta $coverage {} REVIEW_REQUIRED REVIEW_REQUIRED

# A complete explicit empty table is different from a truncated report.
proc write_fixture {path data} {
    set f [open $path w]
    puts $f $data
    close $f
}
close [file tempfile path]
set body "| Unconstrained Path Table\nPath Group  From Clock  To Clock"
try {
    write_fixture $path $body
    expect "truncated table" [::matrix_sta::unconstrained_groups $path] UNPARSED
    append body "\n| Timing Details"
    write_fixture $path $body
    expect "complete empty table" [::matrix_sta::unconstrained_groups $path] {}
    write_fixture $path "$body\nPath Group: (none)"
    expect "details contradict empty table" [::matrix_sta::unconstrained_groups $path] UNPARSED
} finally {
    file delete -- $path
}
puts "PASS: $checks timing verdict and coverage checks"
