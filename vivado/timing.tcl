namespace eval ::matrix_sta {
    variable last_dir ""
    variable metrics
    variable coverage_keys {no_clock constant_clock pulse_width_clock unconstrained_internal_endpoints
        no_input_delay no_output_delay partial_input_delay partial_output_delay
        multiple_clock generated_clocks loops latch_loops}
}

proc ::matrix_sta::save_summary {} {
    variable last_dir
    variable metrics
    set f [open [file join $last_dir summary.tsv.tmp] w]
    puts $f "key\tvalue"
    dict for {key value} $metrics {
        puts $f "$key\t[string map [list \t { } \r { } \n { }] $value]"
    }
    close $f
    file rename -force [file join $last_dir summary.tsv.tmp] [file join $last_dir summary.tsv]
}

proc ::matrix_sta::stage {name} {
    variable metrics
    dict set metrics stage $name
    save_summary
}

proc ::matrix_sta::write_budget {path period budget} {
    set f [open $path w]
    puts $f [format {create_clock -name core_clk -period %.9g [get_ports clk]} $period]
    # Port budgets apply to a synchronous parent block, including reset and
    # configuration. They model on-chip boundaries, not pads or board traces.
    foreach {direction ports} {input {DIRECTION == IN && NAME != "clk"} output {DIRECTION == OUT}} {
        foreach {kind value} [list min 0 max $budget] {
            puts $f [format {set_%s_delay -clock [get_clocks core_clk] -%s %.9g [get_ports -filter {%s}]} \
                              $direction $kind $value $ports]
        }
    }
    close $f
}

proc ::matrix_sta::path_report {name delay filters} {
    variable last_dir
    set paths [get_timing_paths -delay_type $delay -max_paths 1 -sort_by slack \
                                 -no_report_unconstrained {*}$filters]
    if {![llength $paths]} {return NA}
    report_timing -delay_type $delay -max_paths 10 -sort_by slack -path_type full_clock_expanded \
        -no_report_unconstrained {*}$filters -file [file join $last_dir ${name}.rpt]
    return [get_property SLACK [lindex $paths 0]]
}

proc ::matrix_sta::coverage_counts {path} {
    variable coverage_keys
    set f [open $path r]
    set contents [read $f]
    close $f
    set counts [dict create]
    foreach key $coverage_keys {
        set pattern [format {checking\s+%s\s*\(\s*([0-9]+)\s*\)} $key]
        if {[regexp -nocase $pattern $contents unused n]} {
            dict set counts $key $n
        } else {
            dict set counts $key UNPARSED
        }
    }
    return $counts
}

proc ::matrix_sta::pulse_slack {path} {
    set f [open $path r]
    set armed 0
    set result UNPARSED
    while {[gets $f line] >= 0} {
        if {[regexp {WNS\(ns\).*WHS\(ns\).*WPWS\(ns\)} $line]} {set armed 1; continue}
        if {!$armed || [regexp {^[[:space:]-]*$} $line]} {continue}
        set columns [regexp -all -inline {\S+} $line]
        if {[llength $columns] == 12 && [string is double -strict [lindex $columns 8]]} {
            set result [lindex $columns 8]
        }
        break
    }
    close $f
    return $result
}

# Read the explicit table as well as check_timing. The v1 report had zero
# "unconstrained_internal_endpoints" but contained a (none) -> core_clk group.
proc ::matrix_sta::unconstrained_groups {path} {
    set ch [open $path r]
    set lines [split [read $ch] \n]
    close $ch
    set section 0
    set header 0
    set details 0
    set uncovered_detail 0
    set groups {}
    foreach raw $lines {
        set line [string trim $raw]
        if {$line eq "| Unconstrained Path Table"} {set section 1; continue}
        if {$line eq "| Timing Details"} {set details 1; set section 0; continue}
        if {$details && [regexp -nocase {^Path Group:\s+\(none\)$|^Slack\s*:\s*[+]?inf\M} $line]} {
            set uncovered_detail 1
        }
        if {!$section} {continue}
        if {[regexp {^\| [[:alpha:]]} $line]} {set section 0; continue}
        if {[regexp {^Path Group\s+From Clock\s+To Clock} $line]} {set header 1; continue}
        if {!$header || $line eq "" || [regexp {^[[:space:]-]+$} $line]} {continue}
        if {![regexp -nocase {^No (unconstrained )?paths (found|to report)\.?$} $line]} {lappend groups $line}
    }
    if {!$header || !$details || ($uncovered_detail && ![llength $groups])} {return UNPARSED}
    return $groups
}


# The parent register Q is a physical launch point. Every implemented address
# bit needs a timed setup AND hold path ending inside the child. The worst path
# from a launch bit may target an enable or bank selection instead of an address
# pin. Separately report the original three capture destinations as a group.
proc ::matrix_sta::address_paths {side} {
    variable metrics
    variable last_dir
    set rows [open [file join $last_dir address_bits.tsv] w]
    puts $rows "signal\tbit\tlaunch_cells\tsetup_slack_ns\tsetup_endpoint\tsetup_clocks\thold_slack_ns\thold_endpoint\thold_clocks"
    set ffs [get_cells -hierarchical -quiet -filter {REF_NAME =~ FD* && NAME =~ *addr_q_reg*}]
    foreach {signal width} {load_addr 13 cfg_addr 8 out_read_addr 13} {
        if {$side eq "dedicated" && $signal eq "cfg_addr"} {
            dict set metrics cfg_addr_scope NO_PROGRAM_STORE
            continue
        }
        set pattern [format {(^|[./])%s_q_reg\[([0-9]+)\](_.*)?$} $signal]
        set by_bit {}
        foreach ff $ffs {
            if {[regexp $pattern [get_property NAME $ff] -> prefix index]} {
                dict lappend by_bit $index $ff
            }
        }
        set passed_bits 0
        set all_launch {}
        set unresolved {}
        for {set index 0} {$index < $width} {incr index} {
            if {![dict exists $by_bit $index]} {
                puts $rows "$signal\t$index\tMISSING\tNA\tNA\tNA\tNA\tNA\tNA"
                lappend unresolved $index
                continue
            }
            set launches [dict get $by_bit $index]
            lappend all_launch {*}$launches
            set fields [list $signal $index [join $launches {,}]]
            set valid 1
            foreach kind {max min} {
                set paths [get_timing_paths -quiet -delay_type $kind -max_paths 1 -sort_by slack \
                               -no_report_unconstrained -from $launches]
                set value NA
                set sink NA
                set clocks NA
                if {[llength $paths]} {
                    set path [lindex $paths 0]
                    set sink [get_property ENDPOINT_PIN $path]
                    set value [get_property SLACK $path]
                    set clocks "[get_property STARTPOINT_CLOCK $path]->[get_property ENDPOINT_CLOCK $path]"
                }
                if {![number $value] || ![regexp {(^|/)core/} $sink] || $clocks ne "core_clk->core_clk"} {
                    set valid 0
                }
                lappend fields $value $sink $clocks
            }
            puts $rows [join $fields \t]
            if {$valid} {incr passed_bits} else {lappend unresolved $index}
        }
        dict set metrics ${signal}_bits_expected $width
        dict set metrics ${signal}_bits_timed_in_core $passed_bits
        dict set metrics ${signal}_bits_unverified $unresolved
        set ports [get_ports -quiet -regexp [format {^%s\[[0-9]+\]$} $signal]]
        foreach {kind label} {max setup min hold} {
            set value NA
            if {[llength $all_launch]} {
                set value [path_report parent_${signal}_all_$label $kind [list -from $all_launch]]
            }
            dict set metrics ${signal}_all_${label}_ns $value
            set exterior NA
            if {[llength $ports] == $width && [llength $all_launch]} {
                set exterior [path_report outer_to_parent_${signal}_$label $kind [list -from $ports -to $all_launch]]
            }
            dict set metrics outer_${signal}_${label}_ns $exterior
        }

        # Gate a known class of sinks. These name families are visible in the
        # original Vivado 2023.2 routed reports. A renamed or absent family is
        # recorded for review instead of silently accepting an empty query.
        switch $signal {
            load_addr {
                set cells [get_cells -hier -quiet -filter {REF_NAME =~ FD* && NAME =~ *core/dp/load_address_q_reg*}]
                set pin_pattern {REF_PIN_NAME == D}
            }
            cfg_addr {
                set cells [get_cells -hier -quiet -filter {REF_NAME =~ RAM* && NAME =~ *core/*control_store*}]
                set pin_pattern {DIRECTION == IN && (REF_PIN_NAME =~ WADR* || REF_PIN_NAME =~ A*)}
            }
            out_read_addr {
                set cells [get_cells -hier -quiet -filter {REF_NAME =~ RAMB* && NAME =~ *core/dp/output_words*}]
                set pin_pattern {REF_PIN_NAME =~ ADDR*}
            }
        }
        set pins {}
        if {[llength $cells]} {set pins [get_pins -quiet -of_objects $cells -filter $pin_pattern]}
        foreach {kind label} {max setup min hold} {
            set value NA
            if {[llength $pins] && [llength $all_launch]} {
                set value [path_report parent_to_core_${signal}_$label $kind [list -from $all_launch -to $pins]]
            }
            dict set metrics ${signal}_target_${label}_ns $value
        }
    }
    close $rows
}

proc ::matrix_sta::number {value} {
    return [regexp {^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)$} $value]
}

# Keep the sampled address-path verdict distinct from the complete OOC timing
# verdict. An exterior input-to-parent hold failure still fails the OOC top.
proc ::matrix_sta::verdict {m mode coverage uncovered} {
    variable coverage_keys
    set missing {}
    set negative {}
    set address_keys {}
    foreach signal {load_addr cfg_addr out_read_addr} {
        if {$signal eq "cfg_addr" && $mode eq "dedicated"} {continue}
        if {[dict get $m ${signal}_bits_expected] != [dict get $m ${signal}_bits_timed_in_core]} {
            lappend missing "$signal launch bit coverage"
        }
        foreach label {setup hold} {lappend address_keys ${signal}_target_${label}_ns}
    }
    foreach key $address_keys {
        set v [dict get $m $key]
        if {![number $v]} {lappend missing $key} elseif {$v < 0} {lappend negative "$key=$v"}
    }
    # All bits might have paths, while an unrelated fanout of an address
    # register (clock enable or bank select) fails the timing requirement.
    foreach label {setup hold} {
        foreach signal {load_addr cfg_addr out_read_addr} {
            if {$signal eq "cfg_addr" && $mode eq "dedicated"} {continue}
            set key ${signal}_all_${label}_ns
            set v [dict get $m $key]
            if {![number $v]} {lappend missing $key} elseif {$v < 0} {lappend negative "$key=$v"}
        }
    }
    set routed [expr {[dict get $m fully_routed] && ![dict get $m route_errors]}]
    if {$routed} {
        set address_result [expr {[llength $negative] ? "NOT_MET" : [llength $missing] ? "REVIEW_REQUIRED" : "MET"}]
    } else {
        lappend missing "incomplete or erroneous routing"
        set address_result REVIEW_REQUIRED
    }
    set whole_keys {setup_slack_ns hold_slack_ns reg_to_reg_setup_ns reg_to_reg_hold_ns
                    input_to_reg_setup_ns input_to_reg_hold_ns reg_to_output_setup_ns reg_to_output_hold_ns pulse_width_slack_ns}
    foreach signal {load_addr cfg_addr out_read_addr} {
        if {$signal eq "cfg_addr" && $mode eq "dedicated"} {continue}
        foreach label {setup hold} {lappend whole_keys outer_${signal}_${label}_ns}
    }
    foreach key $whole_keys {
        set v [dict get $m $key]
        if {![number $v]} {lappend missing $key} elseif {$v < 0} {lappend negative "$key=$v"}
    }
    if {$uncovered ne {}} {lappend missing "unconstrained path groups: $uncovered"}
    foreach key $coverage_keys {
        if {![dict exists $coverage $key] || [dict get $coverage $key] ne "0"} {lappend missing "coverage: $key"}
    }
    if {[dict get $m drc_errors] || [dict get $m drc_critical_warnings]} {lappend missing "DRC"}
    set status [expr {[llength $negative] ? "NOT_MET" : [llength $missing] ? "REVIEW_REQUIRED" : "MET"}]
    return [dict create status $status parent_address_paths $address_result \
                reason [join [concat $negative $missing] {, }]]
}
