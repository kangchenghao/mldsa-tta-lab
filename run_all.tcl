# Source in a fresh Vivado Tcl Console, or: vivado -mode batch -source run_all.tcl
# No project, board, external Python packages, or vendor IP needed.
namespace eval ::matrix_lab {}
proc ::matrix_lab::note {dir message} {
    set f [open [file join $dir run.txt] a]
    puts $f $message
    close $f
    puts $message
}

proc ::matrix_lab::record_inputs {root dest} {
    set sources {run_all.tcl tests/parent_tb.sv tests/programs.svh}
    foreach pattern {rtl/*.sv rtl/*.svh vectors/*.hex vivado/*.tcl} {
        foreach path [glob -nocomplain -directory $root $pattern] {
            lappend sources [string range $path [expr {[string length $root]+1}] end]
        }
    }
    set out [open [file join $dest input_sources.tsv] w]
    try {
        puts $out "relative_path\tbytes\tcrc32"
        foreach source [lsort -unique $sources] {
            set in [open [file join $root $source] rb]
            try {set bytes [read $in]} finally {close $in}
            puts $out "$source\t[string length $bytes]\t[format %08x [zlib crc32 $bytes]]"
        }
    } finally {
        close $out
    }
}

proc ::matrix_lab::main {root} {
    set part xc7k325tffg676-2
    set period 10.0
    set id "[clock format [clock seconds] -gmt 1 -format %Y%m%dT%H%M%SZ]-[clock clicks]-[pid]"
    set dest [file join $root return_reports $id]
    set work [file join $root runs $id]
    file mkdir $dest $work
    note $dest "Vivado [version -short], $part, ${period}ns, same-clock registered parent"
    note $dest "Return this folder: $dest"
    record_inputs $root $dest
    if {[catch {::matrix_xsim::run $root [file join $dest simulation] [file join $work simulation]} simulation]} {
        note $dest "SIMULATION FAILED: $simulation"
        error "Simulation stopped. Return $dest"
    }
    note $dest "Both controllers passed the two seeds and two batch sizes in XSim."
    set original_threads [get_param general.maxThreads]
    set failures {}
    set result [catch {
        # Use the same setting for both sides; prevents the parallel router
        # stall observed on the original Windows workstation. Restore on exit.
        set_param general.maxThreads 1
        set f [open [file join $dest timing_and_latency.csv] w]
        puts $f "controller,jobs,period_ns,whole_parent_status,parent_address_paths,core_compute_cycles,parent_compute_cycles,serial_to_visible_cycles,serial_to_readback_cycles,serial_to_visible_us_at_closed_target,serial_to_readback_us_at_closed_target"
        foreach side {dedicated tta} {
            set reportdir [file join $dest $side]
            set workdir [file join $work $side]
            if {[catch {::matrix_sta::run $root $side $part $period $reportdir $workdir} m]} {
                note $dest "$side TOOL_ERROR: $m"
                set m [dict create status TOOL_ERROR parent_address_paths NOT_RUN]
            }
            set status [dict get $m status]
            set paths [dict get $m parent_address_paths]
            note $dest "$side: whole parent $status, address paths $paths"
            if {$status ne "MET"} {lappend failures $side}
            foreach jobs {1 4} {
                lassign [dict get $simulation $side $jobs 0] words core parent written visible readback
                set visible_us {}
                set readback_us {}
                if {$status eq "MET"} {
                    set visible_us [format %.4f [expr {$period*$visible/1000.0}]]
                    set readback_us [format %.4f [expr {$period*$readback/1000.0}]]
                }
                puts $f [join [list $side $jobs $period $status $paths $core $parent $visible $readback $visible_us $readback_us] ,]
            }
            flush $f
        }
    } reason options]
    if {[info exists f]} {close $f}
    set_param general.maxThreads $original_threads
    note $dest "Return this folder: $dest"
    if {$result} {return -options $options $reason}
    if {[llength $failures]} {error "See $dest for [join $failures { and }] setup, hold and check coverage."}
    return $dest
}

set ::matrix_lab::root [file dirname [file normalize [info script]]]
foreach helper {timing implement simulate} {source [file join $::matrix_lab::root vivado $helper.tcl]}
if {![llength [info commands synth_design]]} {error "Please use the Vivado Tcl Console."}
::matrix_lab::main $::matrix_lab::root
