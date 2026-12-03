proc ::matrix_sta::implement {root mode part period} {
    variable last_dir
    variable metrics
    set rtl [file join $root rtl]
    set sources {}
    foreach name {datapath.sv tta_control.sv dedicated.sv mldsa_accel.sv parent.sv} {
        set src [file join $rtl $name]
        if {![file isfile $src]} {error "Missing RTL source $src"}
        lappend sources $src
    }
    if {![file isfile [file join $rtl dedicated_table.svh]]} {error "Missing dedicated_table.svh"}
    set xdc [file join $last_dir interface.xdc]
    # Preserve the same parent budget at every period. These are the v1
    # 100-MHz constraints, now applied to the external ports of the parent.
    set budget 2.0
    write_budget $xdc $period $budget
    dict set metrics input_delay_min_ns 0
    dict set metrics input_delay_max_ns $budget
    dict set metrics output_delay_min_ns 0
    dict set metrics output_delay_max_ns $budget

    stage synthesis
    set_property include_dirs [list $rtl] [current_fileset]
    read_verilog -sv $sources
    read_xdc $xdc
    synth_design -top mldsa_parent -part $part -mode out_of_context -flatten_hierarchy rebuilt \
                 -include_dirs [list $rtl] -generic PROGRAMMABLE=[expr {$mode eq "tta"}]
    set clock [get_clocks -quiet core_clk]
    if {[llength $clock] != 1 || [llength [get_clocks -quiet *]] != 1} {
        error "Expected exactly one constrained design clock, core_clk"
    }
    if {abs([get_property PERIOD $clock] - $period) > 0.001} {error "Applied clock period differs from request"}
    # The same device gives both designs the same assumed external clock buffer.
    set sites [get_sites -quiet BUFGCTRL_X0Y16]
    if {![llength $sites]} {
        set sites [get_sites -quiet -filter {SITE_TYPE == BUFGCTRL || SITE_TYPE == BUFGCE}]
    }
    if {![llength $sites]} {error "No supported external BUFG site for the OOC clock on $part"}
    set site [lindex [lsort -dictionary [get_property NAME $sites]] 0]
    set_property HD.CLK_SRC $site [get_ports clk]
    dict set metrics assumed_external_bufg $site
    report_utilization -file [file join $last_dir utilization_synth.rpt]

    stage optimization
    opt_design
    stage placement
    place_design
    stage postplace_physopt
    phys_opt_design -directive ExploreWithAggressiveHoldFix
    stage routing
    route_design
    set hold_paths [get_timing_paths -delay_type min -max_paths 1 -sort_by slack -no_report_unconstrained]
    if {[llength $hold_paths] && [get_property SLACK [lindex $hold_paths 0]] < 0} {
        report_timing_summary -delay_type min_max -report_unconstrained -max_paths 3 \
            -file [file join $last_dir initial_route_summary.rpt]
        stage postroute_hold_fix
        if {[catch {phys_opt_design -aggressive_hold_fix} hold_reason]} {
            dict set metrics postroute_hold_fix "unavailable: $hold_reason"
        } else {
            dict set metrics postroute_hold_fix attempted
        }
        if {![report_route_status -boolean_check ROUTED_FULLY]} {route_design}
    } else {
        dict set metrics postroute_hold_fix not_needed
    }
    stage postroute_reports
    write_checkpoint [file join [pwd] routed.dcp]
    report_route_status -file [file join $last_dir route_status.rpt]
    dict set metrics fully_routed [report_route_status -boolean_check ROUTED_FULLY]
    dict set metrics route_errors [report_route_status -boolean_check ERRORS_IN_ROUTES]
    report_utilization -file [file join $last_dir utilization.rpt]
    report_utilization -hierarchical -file [file join $last_dir utilization_hierarchical.rpt]
    report_clocks -file [file join $last_dir clocks.rpt]
    check_timing -verbose -file [file join $last_dir check_timing.rpt]
    set coverage [coverage_counts [file join $last_dir check_timing.rpt]]
    set metrics [dict merge $metrics $coverage]
    report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose \
                          -max_paths 10 -file [file join $last_dir timing_summary.rpt]
    set uncovered [unconstrained_groups [file join $last_dir timing_summary.rpt]]
    dict set metrics unconstrained_groups [expr {$uncovered eq "UNPARSED" ? "UNPARSED" : [llength $uncovered]}]
    dict set metrics unconstrained_group_detail $uncovered
    report_pulse_width -all_violators -file [file join $last_dir pulse_width_violations.rpt]
    dict set metrics pulse_width_slack_ns [pulse_slack [file join $last_dir timing_summary.rpt]]
    report_drc -name mldsa_routed_drc -file [file join $last_dir drc.rpt]
    set violations [get_drc_violations -quiet -name mldsa_routed_drc]
    set drc_errors 0
    set drc_critical 0
    foreach v $violations {
        set severity [string tolower [get_property SEVERITY $v]]
        if {$severity eq "error"} {incr drc_errors}
        if {$severity eq "critical warning"} {incr drc_critical}
    }
    dict set metrics drc_total [llength $violations]
    dict set metrics drc_errors $drc_errors
    dict set metrics drc_critical_warnings $drc_critical

    set regs [all_registers -clock $clock]
    if {![llength $regs]} {error "No sequential elements for core_clk"}
    set inputs [get_ports -filter {DIRECTION == IN && NAME != "clk"}]
    set outputs [get_ports -filter {DIRECTION == OUT}]
    foreach {delay label} {max setup min hold} {
        dict set metrics ${label}_slack_ns [path_report all_$label $delay {}]
        foreach {name filters} [list reg_to_reg [list -from $regs -to $regs] \
                                     input_to_reg [list -from $inputs -to $regs] \
                                     reg_to_output [list -from $regs -to $outputs] \
                                     input_to_output [list -from $inputs -to $outputs]] {
            dict set metrics ${name}_${label}_ns [path_report ${name}_$label $delay $filters]
        }
    }
    address_paths $mode
    set metrics [dict merge $metrics [verdict $metrics $mode $coverage $uncovered]]
    stage complete
}

# Each implementation lives in an isolated project. Partial metrics are
# flushed to disk to aid diagnosis on workstation/tool failure.
proc ::matrix_sta::run {root mode part period reportdir workdir} {
    variable last_dir
    variable metrics
    set last_dir $reportdir
    file mkdir $last_dir $workdir
    set metrics [dict create status RUNNING stage setup vivado_version [version -short] \
        scope same_clock_parent_ooc mode $mode part $part period_ns $period \
        max_threads [get_param general.maxThreads] parent_address_paths NOT_RUN]
    save_summary
    set cwd [pwd]
    set previous [current_project -quiet]
    set project {}
    set failed [catch {
        cd $workdir
        set project [create_project -in_memory -part $part mldsa_${mode}_[clock clicks -microseconds]]
        implement $root $mode $part $period
    } result options]
    set cleanup [catch {
        if {$project ne ""} {current_project $project; close_project}
        if {$previous ne ""} {current_project $previous}
    } cleanup_detail]
    cd $cwd
    if {$failed} {
        dict set metrics status TOOL_ERROR
        dict set metrics reason $result
    }
    if {$cleanup} {
        dict set metrics status TOOL_ERROR
        dict set metrics cleanup_error $cleanup_detail
    }
    save_summary
    return $metrics
}
