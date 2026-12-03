namespace eval ::matrix_xsim {}

# Prefer native Windows tools. The .bat wrappers in 2023.2 can split
# -generic_top NAME=value and -testplusarg NAME=value into multiple tokens.
proc ::matrix_xsim::tool {name} {
    if {[info exists ::env(XILINX_VIVADO)]} {
        set base [file join $::env(XILINX_VIVADO) bin]
        if {$::tcl_platform(platform) eq "windows"} {
            foreach file [list [file join $base unwrapped win64.o $name.exe] [file join $base $name.exe]] {
                if {[file isfile $file]} {return [list $file]}
            }
        } else {
            set file [file join $base $name]
            if {[file executable $file]} {return [list $file]}
        }
    }
    if {$::tcl_platform(platform) eq "windows"} {
        set cmd [auto_execok $name.exe]
    } else {
        set cmd [auto_execok $name]
    }
    if {$cmd eq {}} {error "Cannot locate native $name in the Vivado settings environment."}
    return $cmd
}

proc ::matrix_xsim::invoke {command log} {
    if {[catch {exec {*}$command > $log 2>@1} reason]} {error "$reason (see [file tail $log])"}
}

proc ::matrix_xsim::read_pass {paths jobs side} {
    set pattern {^PARENT_PASS words=(\d+) core_compute=(\d+) parent_compute=(\d+) serial_to_write=(\d+) serial_to_visible=(\d+) serial_to_readback=(\d+)$}
    set rows {}
    foreach path $paths {
        if {![file isfile $path]} {continue}
        set f [open $path r]
        set content [read $f]
        close $f
        set count 0
        foreach raw [split $content \n] {
            set line [string trim $raw]
            if {[regexp -nocase {^(fatal(_error)?|error)\s*:} $line]} {error "$path: $line"}
            if {[regexp $pattern $line -> words core parent write visible readback]} {
                incr count
                lappend rows [list $words $core $parent $write $visible $readback]
            }
        }
        if {$count > 1} {error "$path: duplicate parent completion marker"}
    }
    set rows [lsort -unique $rows]
    if {[llength $rows] != 1} {error "Missing or inconsistent parent readback/latency markers in $paths"}
    set row [lindex $rows 0]
    lassign $row words core parent write visible readback
    set expected_core [expr {$jobs == 1 ? 14178 : 54885}]
    set image_words [expr {$side eq "dedicated" ? 0 : ($jobs == 1 ? 42 : 166)}]
    set loads [expr {7680 + 1280*$jobs + 256 + $image_words}]
    if {$words != 1536*$jobs || $core != $expected_core || $parent != $core+2 ||
        $write != $loads+$core+1 || $visible != $write+1 || $readback != $visible+$words+2} {
        error "Unexpected parent simulation metrics for $side, jobs=$jobs: $row"
    }
    return $row
}

proc ::matrix_xsim::run {root reportdir workdir} {
    file mkdir $reportdir $workdir
    set cwd [pwd]
    set code [catch {
        cd $workdir
        file mkdir vectors
        foreach name {matrix-0 matrix-1 expected-0 expected-1 y zetas programs} {
            file copy [file join $root vectors $name.hex] [file join vectors $name.hex]
        }
        set sources {}
        foreach name {datapath tta_control dedicated mldsa_accel parent} {
            lappend sources [file join $root rtl $name.sv]
        }
        lappend sources [file join $root tests parent_tb.sv]
        set xvlog [tool xvlog]
        set xelab [tool xelab]
        set xsim [tool xsim]
        invoke [concat $xvlog [list -sv -work mldsa -i [file join $root rtl] -i [file join $root tests]] $sources] \
            [file join $reportdir compile.log]
        set all_rows {}
        foreach {side programmable} {dedicated 0 tta 1} {
            invoke [concat $xelab [list mldsa.parent_tb -generic_top PROGRAMMABLE=$programmable \
                -s sim_$side -timescale 1ns/1ps]] [file join $reportdir $side.elab.log]
            foreach jobs {1 4} {
                foreach seed {0 1} {
                    set id $side-j$jobs-s$seed
                    puts "XSim $id"
                    set stdout [file join $reportdir $id.console.log]
                    set simlog [file join $reportdir $id.sim.log]
                    invoke [concat $xsim [list sim_$side -R -onfinish quit -onerror quit -log $simlog \
                        -testplusarg JOBS=$jobs -testplusarg SEED=$seed]] $stdout
                    set row [read_pass [list $stdout $simlog] $jobs $side]
                    dict set all_rows $side $jobs $seed $row
                }
                if {[dict get $all_rows $side $jobs 0] ne [dict get $all_rows $side $jobs 1]} {
                    error "$side: parent timing differs between seed fixtures"
                }
            }
        }
        set f [open [file join $reportdir summary.csv] w]
        puts $f "controller,jobs,seed,verified_words,core_compute,parent_compute,serial_to_write,serial_to_visible,serial_to_readback"
        dict for {side workloads} $all_rows {
            dict for {jobs fixtures} $workloads {
                dict for {seed row} $fixtures {puts $f [join [concat [list $side $jobs $seed] $row] ,]}
            }
        }
        close $f
        set all_rows
    } result options]
    cd $cwd
    if {$code} {return -options $options $result}
    return $result
}
