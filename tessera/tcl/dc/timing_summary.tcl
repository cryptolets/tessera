# Tessera: the worst timing paths of a pass, as JSON Lines for Python to load.
#
#   tessera_timing_summary <out file> <pass> <linked child refs>
#
# Records, one per line:
#   {"kind":"child","pass","cell","ref","registers"}
#   {"kind":"path","pass","sel","child","group","slack","arrival","required",
#    "startpoint","endpoint","input_delay","output_delay","setup","split"}
#   {"kind":"error","pass","message"}
# sel is "group" (worst path of a path group), "in"/"out" (worst path through
# a child's input/output pins) or "internal" (worst register to register path
# inside a clocked child). split is [[owner, ns], ...]: the time each run of
# points spent in a child cell, or in the parent ("").
# The summary only explains the reports, so it never stops dc.tcl.

proc tessera_ts_str {s} {
  return "\"[string map {\\ \\\\ \" \\\" \n \\n \r \\r \t \\t} $s]\""
}

# DC gives times as text, and INFINITY on an unconstrained path, which JSON
# cannot hold. Tcl reads "Inf" as a number, so it is checked by name.
proc tessera_ts_num {v} {
  if {[string is double -strict $v] && ![string match -nocase *inf* $v] \
        && ![string match -nocase *nan* $v]} {
    return [format %.9g $v]
  }
  return null
}

# The child cell a pin is inside. The "/" keeps a parent register named
# after the child, such as <cell>_x_reg, out of the child.
proc tessera_ts_owner {name cells} {
  foreach c $cells {
    if {[string equal -length [expr {[string length $c] + 1}] "$c/" $name]} {
      return $c
    }
  }
  return ""
}

# Each step of the arrival time goes to the owner of the point it reaches.
# Hierarchical pins are not points, so the net into a child counts as the
# child's and the net out of it as the parent's.
proc tessera_ts_split {path cells} {
  set runs {}
  set prev_owner "\0"
  set prev_arrival ""
  foreach_in_collection pt [get_attribute $path points] {
    set arrival [get_attribute $pt arrival]
    if {$prev_arrival eq ""} {
      set prev_arrival $arrival
      continue
    }
    set owner [tessera_ts_owner [get_object_name [get_attribute $pt object]] $cells]
    set step [expr {$arrival - $prev_arrival}]
    set prev_arrival $arrival
    if {$owner eq $prev_owner} {
      lset runs end 1 [expr {[lindex $runs end 1] + $step}]
    } else {
      lappend runs [list $owner $step]
      set prev_owner $owner
    }
  }
  set parts {}
  foreach r $runs {
    lappend parts "\[[tessera_ts_str [lindex $r 0]],[tessera_ts_num [lindex $r 1]]\]"
  }
  return "\[[join $parts ,]\]"
}

proc tessera_ts_paths {fh pass sel child paths cells} {
  foreach_in_collection p $paths {
    # An unconstrained path has no slack to explain
    set slack [tessera_ts_num [get_attribute -quiet $p slack]]
    if {$slack eq "null"} { continue }
    set group [get_attribute -quiet $p path_group]
    set group [expr {[sizeof_collection $group] ? [get_object_name $group] : ""}]
    set fields [list \
      "\"kind\":\"path\"" "\"pass\":$pass" \
      "\"sel\":[tessera_ts_str $sel]" "\"child\":[tessera_ts_str $child]" \
      "\"group\":[tessera_ts_str $group]" "\"slack\":$slack" \
      "\"arrival\":[tessera_ts_num [get_attribute -quiet $p arrival]]" \
      "\"required\":[tessera_ts_num [get_attribute -quiet $p required]]" \
      "\"startpoint\":[tessera_ts_str [get_object_name [get_attribute -quiet $p startpoint]]]" \
      "\"endpoint\":[tessera_ts_str [get_object_name [get_attribute -quiet $p endpoint]]]" \
      "\"input_delay\":[tessera_ts_num [get_attribute -quiet $p startpoint_input_delay_value]]" \
      "\"output_delay\":[tessera_ts_num [get_attribute -quiet $p endpoint_output_delay_value]]" \
      "\"setup\":[tessera_ts_num [get_attribute -quiet $p endpoint_setup_time_value]]" \
      "\"split\":[tessera_ts_split $p $cells]"]
    puts $fh "\{[join $fields ,]\}"
  }
}

# The register pins inside a cell. Brackets in a name are escaped, since a
# filter pattern could read them as a character set.
proc tessera_ts_registers {cell kind} {
  set pattern "[string map {\[ \\\[ \] \\\]} $cell]/*"
  return [filter_collection [all_registers $kind] "full_name=~$pattern"]
}

proc tessera_ts_write {fh pass refs} {
  set cells {}
  foreach ref $refs {
    foreach_in_collection c [get_cells -quiet -hierarchical -filter "ref_name==$ref"] {
      set cell [get_object_name $c]
      lappend cells $cell
      set registers [sizeof_collection [tessera_ts_registers $cell -clock_pins]]
      puts $fh "\{\"kind\":\"child\",\"pass\":$pass,\"cell\":[tessera_ts_str $cell],\"ref\":[tessera_ts_str $ref],\"registers\":$registers\}"
    }
  }

  foreach_in_collection g [get_path_groups -quiet *] {
    set paths [get_timing_paths -delay_type max -max_paths 1 -group [get_object_name $g]]
    tessera_ts_paths $fh $pass group "" $paths $cells
  }

  # The worst path of a group often never enters a child
  foreach ref $refs {
    foreach_in_collection c [get_cells -quiet -hierarchical -filter "ref_name==$ref"] {
      set cell [get_object_name $c]
      foreach dir {in out} {
        set pins [get_pins -quiet -of_objects $c -filter "direction==$dir"]
        if {[sizeof_collection $pins]} {
          set paths [get_timing_paths -delay_type max -max_paths 1 -through $pins]
          tessera_ts_paths $fh $pass $dir $cell $paths $cells
        }
      }
      # A clocked child also has paths that never cross its pins
      set clocks [tessera_ts_registers $cell -clock_pins]
      if {[sizeof_collection $clocks]} {
        set data [tessera_ts_registers $cell -data_pins]
        set paths [get_timing_paths -delay_type max -max_paths 1 -from $clocks -to $data]
        tessera_ts_paths $fh $pass internal $cell $paths $cells
      }
    }
  }
}

proc tessera_timing_summary {out pass refs} {
  if {[catch {open $out w} fh]} {
    echo "Tessera: no timing summary for pass $pass: $fh"
    return
  }
  if {[catch {tessera_ts_write $fh $pass $refs} err]} {
    puts $fh "\{\"kind\":\"error\",\"pass\":$pass,\"message\":[tessera_ts_str $err]\}"
  }
  close $fh
}
