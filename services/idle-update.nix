{ config, pkgs, username, ... }:

# Background prefetch of the next NixOS system, checked daily after an hour of
# quiet CPU and network. Each run:
#  1. resolves GitHub master (where CI commits input and package updates and
#     pre-builds them into the binary cache) and waits until the cache holds
#     that whole system, rather than compiling what CI has not finished on two
#     idle threads; after cacheWaitHours it builds whatever is still missing;
#  2. downloads that system (CI's variant) and keeps it under a GC root;
#  3. best effort, prebuilds the working tree against GitHub's lock, so local
#     packages are ready too (--reference-lock-file, --no-write-lock-file);
#  4. notifies once per commit when it is ready, or when runs keep failing.
# It never writes to ~/system-conf, its flake.lock, the system profile, or the
# boot entries. `os upgrade` (config/zsh/update.zsh) pulls the commit and runs
# the guarded build; `os upgrade --status` reports the state kept here.
#
# Downloads run at about 1 Mbit/s, or 20 Mbit/s once the session has had no
# input for 30 minutes. Local system builds take priority: the watcher stops a
# running prefetch when one starts and resumes it at the next idle hour. A run
# cut short by shutdown or `systemctl stop` resumes after the next boot. Nix
# keeps every store path it finished downloading; only the path in flight at
# the interruption starts over.
let
  user = config.users.users.${username};
  flake = "${user.home}/system-conf";
  # The repo is public; anonymous HTTPS keeps SSH keys (including the FIDO
  # key that waits for a touch) out of a background job.
  repo = "abdulrahman1s/nix-config";
  # CI's variant omits S4MP, whose licensed download is imported by hand and
  # may not exist yet for a new version. The rest of the closure is identical.
  ciAttr = "nixosConfigurations.ci.config.system.build.toplevel";
  localAttr = "nixosConfigurations.default.config.system.build.toplevel";

  # Persisted in system/impermanence.nix.
  stateDir = "/var/lib/idle-update";
  # Marks a run to resume after boot.
  pending = "${stateDir}/pending";
  # The GitHub commit of the build at gcRoot, read by `os upgrade`.
  revFile = "${stateDir}/rev";
  # key=value lines (state, since, rev, message, failures, waiting_since),
  # read by `os upgrade --status`.
  statusFile = "${stateDir}/status";
  # Its mtime is when the watcher may start the next check.
  nextCheck = "${stateDir}/next-check";
  # The last commit the "update ready" notification was decided for, so a run
  # stopped during the working-tree prebuild still notifies when one finishes.
  notifiedFile = "${stateDir}/notified";
  # Direct GC roots for GitHub's system and the working-tree prebuild.
  gcRoot = "/nix/var/nix/gcroots/idle-update";
  gcRootLocal = "/nix/var/nix/gcroots/idle-update-local";
  # Exists in the user's runtime directory while idle-update-away sees no input.
  awayFlag = "idle-update-away";

  # Nix's download-speed is in KiB/s and caps each transfer, so builds also
  # run one substitution at a time to make it a total cap.
  slowKiB = "122"; # 1 Mbit/s
  # Raised rather than removed: no input also describes a film or a call
  # whose player does not inhibit idle.
  awayKiB = "2441"; # 20 Mbit/s
  awaySeconds = "1800";
  # Both SMT threads of physical core 7 (`lscpu -e`).
  cpuThreads = "7 15";
  buildCores = "2";

  idleMinutes = "60";
  # Per-minute averages that count as idle: under 5% of all CPU time and
  # under 25 KB/s on physical NICs.
  idleCpuPermille = "50";
  idleNetBytesPerSec = "25000";
  # Between checks for a new GitHub commit; CI updates inputs daily.
  checkHours = "24";
  # Retry delay while the binary cache lacks part of the system. It is also the
  # watcher's floor between starts, in case a run ends without scheduling one.
  cacheRetryHours = "6";
  # How long an incomplete cache may hold prefetching back before the missing
  # derivations are built locally, so one derivation CI keeps failing on
  # cannot block every update.
  cacheWaitHours = "48";
  failureRetryHours = "24";
  # Consecutive failed runs before a desktop notification (once per streak).
  notifyAfterFailures = "3";
  # Delay after boot before resuming an interrupted run.
  resumeDelaySec = "300";

  gib = 1024 * 1024 * 1024;
  # The same floors as `os upgrade` in config/zsh/update.zsh.
  startDfFloor = toString (35 * gib);
  startBtrfsFloor = toString (20 * gib);
  emergencyDfFloor = toString (20 * gib);
  emergencyBtrfsFloor = toString (8 * gib);
in
{
  systemd.services.idle-update = {
    description = "Download and build the next NixOS system from GitHub master for os upgrade";
    # A rebuild must not restart a prefetch that may be hours into a download.
    restartIfChanged = false;
    path = [
      config.nix.package
      pkgs.git
      pkgs.util-linux
      pkgs.btrfs-progs
      pkgs.gawk
      pkgs.jq
      pkgs.libnotify
      pkgs.nvd
    ];
    serviceConfig = {
      Type = "oneshot";
      StateDirectory = "idle-update";
      # Local builds and NAR decompression run in this cgroup: root uses the
      # store directly rather than through nix-daemon.
      AllowedCPUs = cpuThreads;
      CPUSchedulingPolicy = "idle";
      IOSchedulingClass = "idle";
      # For a oneshot, unlike other services, systemd counts even SIGTERM as a failure.
      SuccessExitStatus = "TERM";
    };
    script = ''
      # Shutdown, `systemctl stop`, and the watcher giving way to a local build
      # must exit before any bookkeeping, so the run resumes later and counts as
      # neither a failure nor a check. SuccessExitStatus makes systemd agree.
      trap 'trap - TERM; kill -TERM $$' TERM

      # Git and evaluation run as the user, so root never evaluates repository
      # code. The daemon ignores download-speed from untrusted users, but source
      # fetches during evaluation happen client-side, where it applies.
      as_user() {
        setpriv --reuid=${username} --regid=${user.group} --init-groups --reset-env \
          ${pkgs.coreutils}/bin/env PATH="$PATH" "$@"
      }

      uid=$(id -u ${username})

      away() {
        [ -e "/run/user/$uid/${awayFlag}" ]
      }

      # Reaches the desktop through the user's session bus; does nothing when
      # nobody is logged in.
      notify() {
        as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
          notify-send --app-name="System update" "$1" "$2" || true
      }

      free_df() {
        df --output=avail -B1 "$1" | awk 'NR == 2 { print $1 }'
      }

      # Conservative Btrfs estimate, parsed like _smart_update_btrfs_min_bytes.
      free_btrfs() {
        local value
        value=$(btrfs filesystem usage -b /nix/store 2>/dev/null | awk '
          /Free \(estimated\):/ {
            for (i = 1; i <= NF; i++) {
              if ($i == "(min:") {
                value = $(i + 1)
                gsub(/[^0-9]/, "", value)
                print value
                exit
              }
            }
          }
        ')
        echo "''${value:-$(free_df /nix/store)}"
      }

      space_ok() {
        [ "$(free_df /nix/store)" -ge "$1" ] && [ "$(free_btrfs)" -ge "$2" ]
      }

      status_value() {
        [ -e ${statusFile} ] || return 0
        sed -n "s/^$1=//p" ${statusFile}
      }

      failures=$(status_value failures)
      failures=''${failures:-0}
      waiting_since=$(status_value waiting_since)
      rev=""

      set_status() {
        printf 'state=%s\nsince=%s\nrev=%s\nmessage=%s\nfailures=%s\nwaiting_since=%s\n' \
          "$1" "$(date +%s)" "$rev" "$2" "$failures" "$waiting_since" > ${statusFile}.tmp
        mv ${statusFile}.tmp ${statusFile}
      }

      schedule_next() {
        touch -d "@$(($(date +%s) + $1 * 3600))" ${nextCheck}
      }

      fail() {
        echo "$1" >&2
        failures=$((failures + 1))
        set_status failed "$1"
        schedule_next ${failureRetryHours}
        rm -f ${pending}
        if [ "$failures" -eq ${notifyAfterFailures} ]; then
          notify "Background system update keeps failing" "$1. See journalctl -u idle-update."
        fi
        exit 1
      }

      # Runs `nix build` at the pace the away flag asks for, restarting it when
      # the flag flips because Nix reads download-speed only at start. Returns
      # 3 when free space falls below the emergency floor.
      build_paced() {
        local installable=$1 link=$2 pace now build
        shift 2
        while :; do
          if away; then pace=${awayKiB}; else pace=${slowKiB}; fi
          echo "building $installable at $pace KiB/s on CPUs ${cpuThreads}"
          nix build "$installable" \
            --out-link "$link" \
            --option download-speed "$pace" \
            --option max-substitution-jobs 1 \
            --option cores ${buildCores} \
            "$@" &
          build=$!
          while kill -0 "$build" 2>/dev/null; do
            if ! space_ok ${emergencyDfFloor} ${emergencyBtrfsFloor}; then
              kill "$build"
              wait "$build" || true
              return 3
            fi
            if away; then now=${awayKiB}; else now=${slowKiB}; fi
            if [ "$now" != "$pace" ]; then
              kill "$build"
              wait "$build" || true
              continue 2
            fi
            sleep 10
          done
          wait "$build"
          return
        done
      }

      if ! space_ok ${startDfFloor} ${startBtrfsFloor}; then
        fail "less than 35 GiB free (or 20 GiB by the Btrfs estimate) on /nix"
      fi

      rev=$(as_user git ls-remote https://github.com/${repo}.git refs/heads/master | awk '{ print $1 }')
      if [ -z "$rev" ]; then
        fail "could not resolve GitHub master"
      fi
      touch ${pending}

      if [ -e ${gcRoot} ] && [ "$(cat ${revFile} 2>/dev/null)" = "$rev" ]; then
        echo "GitHub master is still $rev, which is already downloaded"
      else
        set_status checking "evaluating GitHub master"
        drv=$(as_user nix eval --raw "github:${repo}/$rev#${ciAttr}.drvPath" \
          --option download-speed ${slowKiB}) \
          || fail "GitHub master $rev did not evaluate"

        # The cache itself is the evidence that CI finished this commit. Its
        # check runs are not: the cache workflow builds whatever master is
        # when it starts, not the commit the run is attached to.
        plan=$(nix build --dry-run "$drv^*" 2>&1) || fail "could not plan the build of $drv"
        missing=$(printf '%s\n' "$plan" | awk '
          /^this derivation will be built/ { n = 1 }
          /^these [0-9]+ derivations will be built/ { n = $2 }
          END { print n + 0 }
        ')
        download=$(printf '%s\n' "$plan" | sed -n 's/.* will be fetched (\([^,]*\) download.*/\1/p')
        if [ "$missing" -gt 0 ]; then
          waiting_since=''${waiting_since:-$(date +%s)}
          names=$(printf '%s\n' "$plan" | awk '
            / will be built/ { on = 1; next }
            / will be fetched/ { on = 0 }
            on && /\.drv$/ {
              sub(/^ *\/nix\/store\/[^-]*-/, "")
              sub(/\.drv$/, "")
              printf "%s%s", sep, $0
              sep = ", "
              if (++shown == 3) exit
            }
          ')
          if [ $(($(date +%s) - waiting_since)) -lt $((${cacheWaitHours} * 3600)) ]; then
            echo "$missing derivations are not in the binary cache yet ($names); CI may still be building. Checking again in ${cacheRetryHours} h"
            set_status waiting-for-cache "$missing derivations not in the binary cache yet: $names"
            schedule_next ${cacheRetryHours}
            rm -f ${pending}
            exit 0
          fi
          echo "the binary cache has lacked derivations for over ${cacheWaitHours} h; building $missing locally ($names)"
        fi

        set_status downloading "GitHub master $rev''${download:+, $download to download}"
        status=0
        build_paced "$drv^*" ${gcRoot} || status=$?
        if [ "$status" -eq 3 ]; then
          fail "free space on /nix fell below 20 GiB (or 8 GiB by the Btrfs estimate)"
        fi
        if [ "$status" -ne 0 ]; then
          fail "building GitHub master $rev failed"
        fi
        echo "$rev" > ${revFile}
        waiting_since=""
      fi

      # Best effort: a working tree that is mid-edit, a missing S4MP download,
      # or a package that breaks against the new lock only leaves less
      # prebuilt. It reruns on every check, since the working tree changes, and
      # drops the previous root first so the summary never reads a stale build.
      local_note=""
      rm -f ${gcRootLocal}
      if as_user git -C ${flake} merge-base --is-ancestor "$rev" HEAD 2>/dev/null; then
        echo "${flake} already contains $rev; nothing local to prebuild"
      else
        set_status downloading "prebuilding the working tree against GitHub master $rev"
        src=$(as_user nix flake metadata --json "github:${repo}/$rev" 2>/dev/null | jq -r '.path // empty')
        if [ -n "$src" ] && local_drv=$(as_user nix eval --raw "${flake}#${localAttr}.drvPath" \
          --reference-lock-file "$src/flake.lock" \
          --no-write-lock-file \
          --option download-speed ${slowKiB}); then
          status=0
          build_paced "$local_drv^*" ${gcRootLocal} --keep-going || status=$?
          if [ "$status" -eq 3 ]; then
            fail "free space on /nix fell below 20 GiB (or 8 GiB by the Btrfs estimate)"
          fi
          [ "$status" -eq 0 ] || local_note=" Some local packages did not prebuild."
        else
          local_note=" The working tree did not evaluate, so local packages were not prebuilt."
        fi
      fi

      rm -f ${pending}
      failures=0

      # The working-tree build is what `os upgrade` produces; GitHub's alone
      # would list local-only packages as removed, so only versions count.
      if [ -e ${gcRootLocal} ]; then out=$(readlink -f ${gcRootLocal}); else out=$(readlink -f ${gcRoot}); fi
      changes=$(nvd diff /run/current-system "$out" 2>/dev/null || true)
      printf '%s\n' "$changes"
      updates=$(printf '%s\n' "$changes" | awk '/^\[[UD]/ { n++ } END { print n + 0 }')
      if [ "$updates" -eq 1 ]; then summary="1 package version change"; else summary="$updates package version changes"; fi
      reboot=""
      if [ "$(readlink -f "$out/kernel")" != "$(readlink -f /run/current-system/kernel)" ] \
        || [ "$(readlink -f "$out/kernel-modules")" != "$(readlink -f /run/current-system/kernel-modules)" ]; then
        reboot=" It includes a new kernel or driver, so reboot afterwards."
      fi

      set_status ready "$summary.$reboot$local_note"
      schedule_next ${checkHours}
      echo "ready: $summary.$reboot$local_note"
      if [ "$(cat ${notifiedFile} 2>/dev/null)" != "$rev" ]; then
        if { [ "$updates" -gt 0 ] || [ -n "$reboot" ]; } \
          && ! as_user git -C ${flake} merge-base --is-ancestor "$rev" HEAD 2>/dev/null; then
          notify "System update ready" "$summary from GitHub master $(printf %.7s "$rev").$reboot Run os upgrade to apply it."
        fi
        echo "$rev" > ${notifiedFile}
      fi
    '';
  };

  systemd.services.idle-update-watch = {
    description = "Start idle-update.service after an idle hour, at most daily";
    wantedBy = [ "multi-user.target" ];
    path = [ pkgs.procps ];
    serviceConfig = {
      RuntimeDirectory = "idle-update-watch";
      # Keeps the attempt stamp across watcher restarts (a rebuild), so only
      # a real boot resumes a pending run right away.
      RuntimeDirectoryPreserve = true;
      Restart = "on-failure";
      RestartSec = 60;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
    script = ''
      attempt="$RUNTIME_DIRECTORY/last-attempt"
      # Set when a local build stopped the prefetch, so the next idle hour
      # resumes it instead of waiting out the ${cacheRetryHours}-hour floor.
      yielded="$RUNTIME_DIRECTORY/yielded"

      # A Nix process evaluating or building a flake's system in a login
      # session: `rebuild` and `os upgrade` run one, as does
      # `nix build .#nixosConfigurations...`. idle-update evaluates as the same
      # user, but in system.slice, so the cgroup tells the two apart.
      local_build_running() {
        local pid comm
        for pid in $(pgrep -f '#nixosConfigurations\.'); do
          read -r comm 2>/dev/null < "/proc/$pid/comm" || continue
          [ "$comm" = nix ] || continue
          case "$(cat "/proc/$pid/cgroup" 2>/dev/null)" in
            */user.slice/*) return 0 ;;
          esac
        done
        return 1
      }

      start_update() {
        if local_build_running; then
          echo "a local system build is running; not starting idle-update.service"
          return
        fi
        touch "$attempt"
        rm -f "$yielded"
        systemctl start --no-block idle-update.service
      }

      # Nix locks each store path while fetching or building it, so a local
      # build that needs the same path would wait for the throttled download.
      yield_to_local_build() {
        local_build_running || return 0
        case "$(systemctl show --property=ActiveState --value idle-update.service)" in
          activating | active) ;;
          *) return 0 ;;
        esac
        echo "a local system build started; stopping idle-update.service until the next idle hour"
        systemctl stop idle-update.service
        touch "$yielded"
      }

      read_cpu() {
        local _ user nice system idle iowait irq softirq steal
        read -r _ user nice system idle iowait irq softirq steal _ < /proc/stat
        cpu_total=$((user + nice + system + idle + iowait + irq + softirq + steal))
        cpu_idle=$((idle + iowait))
      }

      # Physical NICs only; veth, bridge, and tunnel traffic would double count.
      read_net() {
        local dev rx tx
        net_bytes=0
        for dev in /sys/class/net/*; do
          [ -e "$dev/device" ] || continue
          read -r rx < "$dev/statistics/rx_bytes"
          read -r tx < "$dev/statistics/tx_bytes"
          net_bytes=$((net_bytes + rx + tx))
        done
      }

      older_than() {
        [ ! -e "$1" ] && [ ! -L "$1" ] && return 0
        [ $(($(date +%s) - $(stat -c %Y "$1"))) -ge "$2" ]
      }

      # idle-update sets next-check after each run: a day after a finished
      # check, sooner while CI's cache is incomplete.
      check_due() {
        [ ! -e ${nextCheck} ] || [ "$(stat -c %Y ${nextCheck})" -le "$(date +%s)" ]
      }

      due() {
        { [ -e "$yielded" ] || older_than "$attempt" $((${cacheRetryHours} * 3600)); } && {
          [ -e ${pending} ] || check_due
        }
      }

      if [ -e ${pending} ] && [ ! -e "$attempt" ]; then
        echo "resuming the interrupted run in ${resumeDelaySec} s"
        sleep ${resumeDelaySec}
        start_update
      fi

      streak=0
      waited=0
      read_cpu
      read_net
      while :; do
        # Idleness is sampled each minute; local builds are checked every 5 s
        # so one waits at most that long for a path the prefetch holds.
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
          sleep 5
          yield_to_local_build
        done

        prev_total=$cpu_total prev_idle=$cpu_idle prev_net=$net_bytes
        read_cpu
        read_net
        busy=$((1000 * ((cpu_total - prev_total) - (cpu_idle - prev_idle)) / (cpu_total - prev_total)))
        rate=$(((net_bytes - prev_net) / 60))

        if ! due; then
          streak=0
          waited=0
          continue
        fi

        # Hourly while due, so a background load that never lets the machine
        # look idle shows up in the journal instead of silently blocking runs.
        waited=$((waited + 1))
        if [ $((waited % 60)) -eq 0 ]; then
          echo "waiting for idle: streak $streak/${idleMinutes} min (cpu $((busy / 10)).$((busy % 10))%, net $((rate / 1000)) KB/s)"
        fi

        if [ "$busy" -lt ${idleCpuPermille} ] && [ "$rate" -lt ${idleNetBytesPerSec} ]; then
          streak=$((streak + 1))
        else
          # Logged so the thresholds can be tuned from the journal.
          if [ "$streak" -ge 15 ]; then
            echo "idle streak ended after $streak min (cpu $((busy / 10)).$((busy % 10))%, net $((rate / 1000)) KB/s)"
          fi
          streak=0
        fi

        if [ "$streak" -ge ${idleMinutes} ]; then
          echo "idle for ${idleMinutes} min; starting idle-update.service"
          start_update
          streak=0
        fi
      done
    '';
  };

  # Tells idle-update the user is away, so it can download faster. swayidle
  # uses ext-idle-notify, which honours idle inhibitors such as video players.
  systemd.user.services.idle-update-away = {
    description = "Flag idle-update while the session has had no input for 30 minutes";
    after = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    wantedBy = [ "graphical-session.target" ];
    serviceConfig = {
      # The user lingers, so the runtime directory outlives the session; clear
      # a stale flag at both ends.
      ExecStartPre = "${pkgs.coreutils}/bin/rm -f %t/${awayFlag}";
      ExecStart = "${pkgs.swayidle}/bin/swayidle timeout ${awaySeconds} '${pkgs.coreutils}/bin/touch %t/${awayFlag}' resume '${pkgs.coreutils}/bin/rm -f %t/${awayFlag}'";
      ExecStopPost = "${pkgs.coreutils}/bin/rm -f %t/${awayFlag}";
      Restart = "on-failure";
      RestartSec = 10;
    };
  };
}
