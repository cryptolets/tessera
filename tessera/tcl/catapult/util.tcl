proc set_tech_lib {tech_type root_dir lib_path lib_name vendor technology \
                   {lib_file ""} {family ""} {speed ""} {part ""}} {
    solution library remove *
    options set Flows/DesignCompiler/CustomScriptDirPath \
        [file normalize "$root_dir/dc_custom_scripts"]

    # An FPGA names a part, and Vivado synthesizes it during this run
    if {[is_fpga $tech_type]} {
        solution library add $lib_name \
            -- -rtlsyntool Vivado -manufacturer $vendor \
            -family $family -speed $speed -part $part
        return
    }

    # A cell library is found by its files, which differ per vendor
    if {$lib_path ne ""} {
        foreach sub {"" db lef lib} {
            options set /ComponentLibs/TechLibSearchPath \
                [file join $lib_path $sub] -append
        }
    }
    if {$lib_file ne ""} {
        solution options set ComponentLibs/SearchPath [file dirname $lib_file] -append
    }

    solution library add $lib_name \
        -- -rtlsyntool DesignCompiler -vendor $vendor -technology $technology
}


proc set_clock {period {clock_uncertainty_ratio 0}} {
    set clk_high_time [expr {$period / 2}]
    set clk_uncertainty [expr {$period * $clock_uncertainty_ratio}]

    directive set -CLOCKS [
        list clk [list \
            -CLOCK_PERIOD $period \
            -CLOCK_UNCERTAINTY $clk_uncertainty \
            -CLOCK_HIGH_TIME $clk_high_time \
        ]
    ]
}

# After set_tech_lib, which removes every library first
proc add_sram_libs {lib_dirs macros} {
    foreach dir $lib_dirs {
        solution options set ComponentLibs/SearchPath $dir -append
    }
    foreach macro $macros {
        solution library add $macro
    }
}

# The resource of a kernel array. Catapult prefixes the C++ name with the
# object and function that hold it, e.g. inst.run:mem:rsc, so it is looked up.
proc memory_rsc {top_class array} {
    set found {}
    foreach p [directive get /$top_class/run/*/MAP_TO_MODULE -match glob -return path] {
        set rsc [string range $p 0 end-[string length /MAP_TO_MODULE]]
        if {[regexp "\[/.:\][string map [list . {\.}] $array]:rsc\$" $rsc]} {
            lappend found $rsc
        }
    }
    if {[llength $found] != 1} {
        error "memory $array: want one array resource under /$top_class/run, found: $found"
    }
    return [lindex $found 0]
}

# directives is a list of array, then that array's name value pairs
proc map_memories {top_class directives} {
    foreach {array opts} $directives {
        set rsc [memory_rsc $top_class $array]
        foreach {name value} $opts {
            directive set $rsc $name $value
        }
    }
}

# Each entry is an array and the access pairs whose order Catapult may
# ignore, as its kernel.yaml gives them, e.g. {mem {read write}}
proc ignore_precedences {top_class arrays} {
    foreach entry $arrays {
        lassign $entry array pairs
        set leaf [lindex [split [memory_rsc $top_class $array] /] end]
        foreach {from to} $pairs {
            ignore_memory_precedences -from *${from}_mem(${leaf}* -to *${to}_mem(${leaf}*
        }
    }
}

proc is_fpga {tech_type} {
    # all fpga tech types start with "fpga"
    return [string match "fpga*" $tech_type]
}

proc save_table { table_fp } {
    solution table export -file $table_fp
}
# The scheduled latency is final at the schedule stage, so the design does
# not have to run to extract to know how many cycles it takes.
proc latency_is_one { design_build_dir } {
    set latency [solution get /DATUM/FIELDS/timing/COLUMNS/tm_latency_cycles/VALUE]
    set fp [open [file join $design_build_dir Catapult latency.txt] w]
    puts $fp $latency
    close $fp
    return [expr {$latency <= 1}]
}

proc set_ii {} {
    global ii
    if {[info exists ii]} { directive set -PIPELINE_INIT_INTERVAL $ii }
}
