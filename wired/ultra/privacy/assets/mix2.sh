# Android mksh. The signed guard prepends one constant mode assignment.
# There are no persistent writes, command parameters, or external config files.
exec 2>/dev/null
PATH=/system/bin
export PATH
cpu=/sys/devices/system/cpu
limits=/sys/module/msm_performance/parameters/cpu_max_freq
top=/dev/stune/top-app
bat=/sys/class/power_supply/battery
therm=/sys/class/thermal
p0=$cpu/cpufreq/policy0
p4=$cpu/cpufreq/policy4
owner=$$

fail() { echo "${1:-ERROR}"; exit 1; }
exact() { IFS= read -r value < "$1" && [ "$value" = "$2" ]; }
number() {
    IFS= read -r n < "$1" || fail
    # Only bounded decimal digits reach the shell's arithmetic parser.
    case "$n" in ''|*[!0-9]*|0?*|?????????*) fail ;; esac
}

power_ok() {
    number "$bat/present"
    [ "$n" = 1 ] || fail LOW
    IFS= read -r health < "$bat/health" && [ -n "$health" ] || fail
    [ "$health" = Good ] || fail LOW
    number "$bat/capacity"
    [ "$n" -le 100 ] || fail
    [ "$n" -gt 20 ] || fail LOW
    number "$bat/voltage_now"
    # Conservative app cutoff in microvolts. This ROM has no voltage_min.
    [ "$n" -gt 3600000 ] || fail LOW
    [ "$n" -le 4500000 ] || fail
    number "$bat/temp"
    [ "$n" -gt 0 ] || fail
    [ "$n" -lt 400 ] || fail HOT
    # The chiron kernel reports these particular TSENS nodes in 0.1 C.
    zone=10
    for sensor in 0 1 2 3 4 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21; do
        dir=$therm/thermal_zone$zone
        exact "$dir/type" "tsens_tz_sensor$sensor" || fail
        number "$dir/temp"
        [ "$n" -gt 0 ] || fail
        [ "$n" -lt 700 ] || fail HOT
        zone=$((zone + 1))
    done
}

check() {
    case "$mode" in performance|boost) power_ok ;; esac
    exact "$p0/scaling_governor" interactive && exact "$p4/scaling_governor" interactive || fail
    # Touch and launch hints legitimately raise the effective minimum. Only
    # boost owns a minimum. Other modes must leave those hints alone.
    if [ "$mode" = boost ]; then exact "$cpu/online" 0-7 || fail; fi
    case "$mode" in
        performance|boost)
            exact "$p0/scaling_max_freq" 1900800 && exact "$p4/scaling_max_freq" 2361600 || fail ;;
    esac
    exact "$a" "$1" && exact "$b" "$2" || fail
}

# On this kernel msm_performance has one shared slot per CPU, not per
# client. Only vote for the two policy leaders, leaving the other six
# slots and the entire input/launch min table untouched.
read_votes() {
    read -r v0 v1 v2 v3 v4 v5 v6 v7 extra < "$limits" || return 1
    [ -z "$extra" ] && [ -n "$v7" ] && [ "${v0%%:*}" = 0 ] && [ "${v4%%:*}" = 4 ]
}
write_votes() { echo "$1" > "$limits"; }
restore_votes() {
    read_votes || return 1
    undo=
    if [ "$v0" = "0:$new_a" ]; then undo=$original0; fi
    if [ "$v4" = "4:$new_b" ]; then undo="${undo:+$undo }$original4"; fi
    [ -n "$undo" ] || return 0
    write_votes "$undo" && read_votes || return 1
    case "$undo" in 0:*) [ "$v0" = "$original0" ] || return 1 ;; esac
    case "$undo" in *4:*) [ "$v4" = "$original4" ] || return 1 ;; esac
    return 0
}

# Wait for the system's short input hint to subside before snapshotting
# boost. Never save a temporary 1036800/1056000 floor as the user's policy.
wait_idle_floor() {
    tries=0
    until exact "$p0/scaling_min_freq" 300000 && exact "$p4/scaling_min_freq" 300000; do
        tries=$((tries + 1))
        [ "$tries" -le 20 ] || fail
        if IFS= read -r -t 0.1 command; then
            case "$command" in stop) echo STOPPED; exit 0 ;; live) ;; *) fail ;; esac
        else
            [ "$?" = 142 ] || fail
        fi
    done
}

IFS= read -r -t 8 request || fail
case "$request" in
    go|verify) ;;
    stop) echo STOPPED; exit 0 ;;
    *) fail ;;
esac
[ "$(getprop ro.product.device)" = chiron ] && [ "$(getprop ro.board.platform)" = msm8998 ] || fail
# Lock an existing, fixed inode read-only. mksh closes numbered descriptors
# across exec, so give toybox flock a duplicate on stdin.
command exec 8< "$p0/scaling_governor" || fail
flock -n 0 <&8 || fail
exact "$p0/related_cpus" "0 1 2 3" && exact "$p4/related_cpus" "4 5 6 7" || fail
if [ "$request" = verify ]; then
    # The previous service lost its terminal response. Only an idle, fully
    # restored device may clear that lease. This phase never writes a node.
    wait_idle_floor
    exact "$p0/scaling_governor" interactive && exact "$p4/scaling_governor" interactive || fail
    exact "$p0/scaling_max_freq" 1900800 && exact "$p4/scaling_max_freq" 2361600 || fail
    exact "$top/schedtune.boost" 0 && exact "$top/schedtune.prefer_idle" 0 || fail
    read_votes || fail
    [ "$v0 $v1 $v2 $v3" = "0:4294967295 1:4294967295 2:4294967295 3:4294967295" ] || fail
    [ "$v4 $v5 $v6 $v7" = "4:2361600 5:2361600 6:2361600 7:2361600" ] || fail
    echo CLEAN
    IFS= read -r -t 8 request || fail
    case "$request" in
        go) ;;
        stop) echo STOPPED; exit 0 ;;
        *) fail ;;
    esac
fi
cap=no
case "$mode" in
    ultra|save)
        cap=yes
        read_votes || fail
        [ "$v0 $v1 $v2 $v3" = "0:4294967295 1:4294967295 2:4294967295 3:4294967295" ] || fail
        [ "$v4 $v5 $v6 $v7" = "4:2361600 5:2361600 6:2361600 7:2361600" ] || fail
        original0=$v0; original4=$v4
        a=$p0/scaling_max_freq; b=$p4/scaling_max_freq
        base_a=1900800; base_b=2361600
        if [ "$mode" = ultra ]; then new_a=960000; new_b=1190400
        else new_a=1478400; new_b=1804800; fi ;;
    performance)
        a=$top/schedtune.boost; b=$top/schedtune.prefer_idle
        base_a=0; base_b=0; new_a=12; new_b=1 ;;
    boost)
        wait_idle_floor
        a=$p0/scaling_min_freq; b=$p4/scaling_min_freq
        base_a=300000; base_b=300000
        new_a=1900800; new_b=2361600 ;;
    *) fail ;;
esac
IFS= read -r old_a < "$a" && IFS= read -r old_b < "$b" || fail
[ "$old_a" = "$base_a" ] && [ "$old_b" = "$base_b" ] || fail

restore_node() {
    IFS= read -r current < "$1" || return 1
    # A new OEM value wins. Never fight the governor or thermal driver.
    [ "$current" = "$2" ] || return 0
    echo "$3" > "$1" && exact "$1" "$3"
}
restore() {
    failed=0
    if [ "$cap" = yes ] && [ "$armed_a" = yes ]; then restore_votes; return; fi
    if [ "$armed_b" = yes ]; then restore_node "$b" "$new_b" "$old_b" || failed=1; fi
    if [ "$armed_a" = yes ]; then restore_node "$a" "$new_a" "$old_a" || failed=1; fi
    [ "$failed" = 0 ]
}

armed_a=no
armed_b=no
run_mode() {
    trap 'exit 1' HUP INT TERM
    trap 'restore; exit 1' PIPE
    check "$old_a" "$old_b"
    # Announce each write before attempting it. The other end of the pipe
    # has both original values and can recover even if this writer dies.
    echo A || exit 1
    armed_a=yes
    if [ "$cap" = yes ]; then
        read_votes && [ "$v0" = "$original0" ] && [ "$v4" = "$original4" ] || fail
        write_votes "0:$new_a 4:$new_b" || fail
        read_votes && [ "$v0" = "0:$new_a" ] && [ "$v4" = "4:$new_b" ] || fail
    else
        echo "$new_a" > "$a" && exact "$a" "$new_a" || fail
        check "$new_a" "$old_b"
        echo B || exit 1
        armed_b=yes
        echo "$new_b" > "$b" && exact "$b" "$new_b" || fail
    fi
    check "$new_a" "$new_b"
    echo READY || exit 1
    missed=0
    while kill -0 "$owner"; do
        case "$mode" in performance|boost) interval=1 ;; *) interval=8 ;; esac
        if IFS= read -r -t "$interval" command; then
            case "$command" in
                stop) echo STOPPED; return ;;
                live) missed=0 ;;
                *) fail ;;
            esac
        else
            [ "$?" = 142 ] || fail
            missed=$((missed + interval))
            [ "$missed" -lt 8 ] || fail
        fi
        if [ "$cap" = yes ]; then
            read_votes && [ "$v0" = "0:$new_a" ] && [ "$v4" = "4:$new_b" ] || fail
        fi
        check "$new_a" "$new_b"
        echo tick || exit 1
    done
    fail
}

supervise() {
    trap '' HUP INT TERM PIPE
    status=ERROR
    while IFS= read -r event; do
        case "$event" in
            A) armed_a=yes ;;
            B) armed_b=yes ;;
            READY) echo READY ;;
            HOT|LOW|STOPPED|ERROR) status=$event ;;
        esac
    done
    restore || status=RESTORE_ERROR
    echo "$status"
    [ "$status" = STOPPED ]
}

run_mode | supervise
