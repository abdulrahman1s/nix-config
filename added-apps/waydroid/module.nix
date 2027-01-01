# Android apps in a window: Waydroid with the driver of package.nix.
#
# It runs natively, without the Nixbox sandbox: Android needs a root service that mounts its
# images and starts a container, which NixPak cannot do. What is confined instead:
#   - the root service sees no home folder, no /persist and no other service's data;
#   - Android opens only the device files it needs: no disks, webcam or input devices
#     (sandbox.patch). It cannot change kernel settings;
#   - what Android plays shows up among the desktop's media players. Titles and covers cross over
#     as plain text and colours, and only the desktop's buttons and volume go the other way;
#   - Android reaches the internet only (firewall.nft);
#   - the desktop side gets a Wayland socket without screen capture, a sound server without a
#     microphone. Copy and paste of text works while an Android window has the focus, over
#     that socket; Waydroid's own bridge, which could read the clipboard any time, is off;
#   - of the user's files, Android sees ~/Downloads only: it is Android's own Download folder,
#     from the second start on. Apps allowed to use storage can change and delete what is in it;
#   - the setup's prebuilt test programs run without network, files or privileges (setup.patch).
# Android's root is still root on this kernel, without a user namespace, because Waydroid
# supports none. This holds against apps, not against a malicious Android image or a kernel exploit.
#
# android.nix says which Android this is. waydroid-update.service sets it up; nothing is done by hand.
{ config, inputs, lanInterface, lib, pkgs, username, ... }:

let
  package = pkgs.addedApps.waydroid;
  android = import ./android.nix;
  armTranslator = pkgs.callPackage ./arm-translator.nix { };
  desktopMedia = pkgs.callPackage ./desktop-media.nix { };
  # Used instead of a download if it happens to be in the Nix store. Not a dependency: nothing
  # fetches or keeps it.
  storeCopy = builtins.unsafeDiscardStringContext (pkgs.fetchurl { inherit (android) url sha256; }).outPath;
  # LXC mounts ~/Downloads in /data/media, but Android serves files to its apps from a second
  # mount of that folder, made later and without what is mounted in it. So it is added there
  # as well, inside Android. The scan makes pictures and videos show up in the apps for them.
  shareDownloads = pkgs.writeText "share-downloads.sh" ''
    source=/data/media/0/Download
    storage=/mnt/pass_through/0/emulated
    grep -q " $source " /proc/mounts || exit 1
    until grep -q " $storage " /proc/mounts; do sleep 0.2; done
    grep -q " $storage/0/Download " /proc/mounts || mount -o bind $source $storage/0/Download || exit 1
    content call --uri content://media --method scan_volume --arg external_primary
  '';
  shareDownloadsService = pkgs.writeText "share-downloads.rc" ''
    service share-downloads /system/bin/sh /system/etc/share-downloads.sh
        user root
        group root media_rw
        disabled
        oneshot
        seclabel u:r:su:s0

    on property:sys.boot_completed=1
        start share-downloads
  '';
  androidGroup = "lxc.payload.waydroid";
  allowedCpus = slice: config.systemd.slices.${slice}.sliceConfig.AllowedCPUs or "";
  home = config.users.users.${username}.home;
  data = "${home}/.local/share/waydroid";
  # Only the sockets made for Android, instead of the user's whole runtime folder.
  sockets = "/run/waydroid-session";

  waylandContext = pkgs.callPackage (inputs.nixbox + "/nix/sandbox/wayland-context.nix") { };

  session = pkgs.writeShellScript "waydroid-session" ''
    set -euo pipefail
    runtime=$XDG_RUNTIME_DIR
    ${pkgs.coreutils}/bin/rm -rf ${sockets}/*
    ${pkgs.coreutils}/bin/mkdir ${sockets}/pulse

    # It ends with this process, which keeps the reading end open.
    exec {ready}< <(exec ${waylandContext}/bin/sandbox-wayland-context ${sockets}/wayland waydroid waydroid 3 3>&1 >&2)
    IFS= read -r -N 1 -t 10 -u "$ready" _ || { echo "no restricted Wayland socket" >&2; exit 1; }

    # Playback only: this server has one output and no input, and refuses to load others.
    # It must not report itself to systemd as Android being ready.
    # The names are what volume menus show: by the program, they would find PulseAudio's own settings.
    PULSE_PROP='application.name=Waydroid application.process.binary=waydroid application.icon_name=waydroid' \
      HOME=/tmp PULSE_RUNTIME_PATH=/tmp/pulse DBUS_SESSION_BUS_ADDRESS=unix:path=/dev/null NOTIFY_SOCKET= ${pkgs.pulseaudio}/bin/pulseaudio -n \
      --daemonize=no --use-pid-file=no --exit-idle-time=-1 --disallow-module-loading=1 --disallow-exit=1 --log-target=stderr \
      -L "module-tunnel-sink server=unix:$runtime/pulse/native sink_name=android rate=48000" \
      -L "module-native-protocol-unix auth-anonymous=1 socket=${sockets}/pulse/native" &

    # Without org.freedesktop.Notifications, Android's notifications stay inside Android.
    ${pkgs.xdg-dbus-proxy}/bin/xdg-dbus-proxy "$DBUS_SESSION_BUS_ADDRESS" /tmp/bus --filter --own=id.waydro.Session &
    for _ in {1..100}; do
      [ -S /tmp/bus ] && [ -S ${sockets}/pulse/native ] && break
      ${pkgs.coreutils}/bin/sleep 0.05
    done

    export WAYLAND_DISPLAY=${sockets}/wayland PULSE_RUNTIME_PATH=${sockets}/pulse DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/bus
    exec ${package}/bin/waydroid --details-to-stdout session start
  '';

  # Runs a program in Android from a root service, as "waydroid shell" does.
  inAndroid = command: builtins.toJSON ([
    "${pkgs.lxc}/bin/lxc-attach" "-P" "/var/lib/waydroid/lxc" "-n" "waydroid" "--clear-env"
    "--set-var" "PATH=/system/bin" "--set-var" "ANDROID_ROOT=/system" "--set-var" "ANDROID_DATA=/data"
    "--set-var" "ANDROID_ART_ROOT=/apex/com.android.art" "--set-var" "ANDROID_I18N_ROOT=/apex/com.android.i18n"
    "--set-var" "ANDROID_TZDATA_ROOT=/apex/com.android.tzdata"
    "--" "/system/bin/sh"
  ] ++ command);
  whileAndroidRuns = {
    wantedBy = [ "paths.target" ];
    pathConfig.PathExists = "/sys/fs/cgroup/${androidGroup}";
  };

  # Whatever opens a window starts the confined session first.
  command = lib.hiPrio (pkgs.writeShellScriptBin "waydroid" ''
    if [ "$EUID" -ne 0 ]; then
      case "''${1:-} ''${2:-}" in
        " " | "first-launch "* | "show-full-ui "* | "session start" | "app launch" | "app intent")
          notify() { echo "$1" >&2; ${pkgs.libnotify}/bin/notify-send Waydroid "$1" || true; }
          case "$(systemctl is-active waydroid-update.service)" in
            activating) notify "Android is still being set up, which takes minutes the first time. Try again soon."; exit 1 ;;
            failed) notify "Android could not be set up: journalctl -u waydroid-update"; exit 1 ;;
          esac
          systemctl --user start waydroid-session.service || {
            notify "Android did not start: journalctl --user -u waydroid-session"
            exit 1
          }
          # Wakes Android, and does not pause or stop it just before the window opens.
          systemctl --user restart waydroid-pause.service || true
          [ "''${1:-}" != session ] || exit 0
          ;;
      esac
    fi
    exec ${package}/bin/waydroid "$@"
  '');

  gpu = "sys-subsystem-waydroid_nvidia-render.device";
  servicePath = package.runtimePath ++ [ config.hardware.nvidia.package.bin pkgs.systemd ];

  # What both root services may see and do.
  confinement = {
    UMask = "0022";
    ProtectSystem = "strict";
    ReadWritePaths = [ "/run" ];
    ProtectHome = "tmpfs"; # /home, /root and /run/user
    TemporaryFileSystem = "/var/lib:mode=0755";
    InaccessiblePaths = [ "-/persist" "-/boot" "-/var/log" "-/run/agenix" "-/run/agenix.d" "-/run/docker.sock" "-/run/libvirt" "-/run/podman" ];
    PrivateTmp = true;
    ProtectKernelModules = true;
    CapabilityBoundingSet = "~CAP_SYS_MODULE CAP_SYS_RAWIO CAP_SYS_BOOT";
  };
in
{
  environment.systemPackages = [ package command ];
  services.dbus.packages = [ package ];
  services.udev.packages = [ package ];
  virtualisation.lxc.enable = true;
  boot.kernelModules = [ "system_heap" ]; # /dev/dma_heap/system: buffers of Android's video codecs

  # One binder for the host and the service, which has its own view of the file system.
  systemd.mounts = [{
    what = "binder";
    where = "/dev/binderfs";
    type = "binder";
    wantedBy = [ "multi-user.target" ];
  }];
  systemd.tmpfiles.rules = [
    "d ${sockets} 0700 ${username} users -"
    "d /run/waydroid-downloads 0700 ${username} users -"
    "d /var/lib/misc 0755 root root -" # dnsmasq leases
    "d /var/lib/waydroid 0755 root root -"
    "d /var/lib/waydroid-nvidia 0755 root root -"
    "d /var/lib/waydroid/images 0755 root root -"
  ];

  # Android's address and name lookups, answered by Waydroid's dnsmasq.
  networking.firewall.interfaces.waydroid0 = {
    allowedUDPPorts = [ 53 67 ];
    allowedTCPPorts = [ 53 ];
  };

  # Not with tmpfiles, which leaves /dev alone until the next boot.
  systemd.services.waydroid-binder = {
    description = "Device links for Android's binder";
    requires = [ "dev-binderfs.mount" ];
    after = [ "dev-binderfs.mount" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.coreutils}/bin/ln -sfn /dev/binderfs/binder /dev/binderfs/hwbinder /dev/binderfs/vndbinder /dev/";
    };
  };

  systemd.services.waydroid-firewall = {
    description = "Keep Android off this computer and the home network";
    before = [ "waydroid-container.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = [
        "${pkgs.nftables}/bin/nft -f ${pkgs.replaceVars ./firewall.nft { lan = lanInterface; }}"
        # Docker drops all forwarded traffic it does not know. The table above has already
        # dropped what Android must not reach, which is final.
        "${pkgs.writeShellScript "waydroid-forward" ''
          for direction in "-i waydroid0" "-o waydroid0"; do
            ${pkgs.iptables}/bin/iptables -w -C FORWARD $direction -j ACCEPT 2>/dev/null ||
              ${pkgs.iptables}/bin/iptables -w -I FORWARD $direction -j ACCEPT
          done
        ''}"
      ];
    };
  };

  # Android writes as many different users. Here they all see files of its media_rw group
  # (1023), and what they save belongs to the desktop user, who runs this.
  programs.fuse.userAllowOther = true;
  systemd.services.waydroid-downloads = {
    description = "Downloads folder for Android";
    before = [ "waydroid-container.service" ];
    partOf = [ "waydroid-container.service" ];
    unitConfig.RequiresMountsFor = [ "${home}/Downloads" ];
    serviceConfig = {
      Type = "forking";
      User = username;
      Environment = "PATH=/run/wrappers/bin"; # fusermount3
      ExecStart = lib.concatStringsSep " " [
        "${pkgs.bindfs}/bin/bindfs"
        "--force-user=1023 --force-group=1023 --perms=ug=rwX,o="
        "--create-with-perms=u=rwX,go=rX --chown-ignore --chgrp-ignore --chmod-ignore"
        "-o allow_other,nosuid,nodev,noexec"
        "${home}/Downloads /run/waydroid-downloads"
      ];
      ExecStop = "/run/wrappers/bin/fusermount3 -uz /run/waydroid-downloads";
    };
  };

  # Started over D-Bus by the first session, not at boot.
  systemd.services.waydroid-container = {
    description = "Waydroid container";
    wants = [ gpu "waydroid-downloads.service" ];
    after = [ gpu "waydroid-downloads.service" "waydroid-binder.service" "waydroid-firewall.service" "waydroid-update.service" ];
    requires = [ "waydroid-binder.service" "waydroid-firewall.service" "waydroid-update.service" ];
    unitConfig.RequiresMountsFor = [ "/var/lib/waydroid" "/var/lib/waydroid-nvidia" data ];
    path = servicePath;
    # Refuses an Android image that was not tested with the loaded NVIDIA module.
    preStart = ''
      # Files here replace those of the images. They are made anew at every start.
      cd /var/lib/waydroid
      rm -rf overlay/system overlay/vendor
      mkdir -p overlay/system/usr/keylayout overlay/vendor
      image_file() { debugfs -R "cat $2" "images/$1.img" 2>/dev/null; }

      install -Dm644 ${shareDownloads} overlay/system/etc/share-downloads.sh
      install -Dm644 ${desktopMedia} overlay/system/etc/desktop-media.jar
      install -Dm644 ${shareDownloadsService} overlay/system/etc/init/share-downloads.rc

      # niri also passes its Mod key on to the window, and Android opens its assistant when
      # that key is pressed alone. So Android's key maps do without it (125 and 126 are Super).
      for map in Generic qwerty; do
        file=system/usr/keylayout/$map.kl
        image_file system /$file | sed -E '/^key +(125|126) /d' > overlay/$file
        # Without the letter A it is no key map: use Android's own.
        grep -qE '^key +30 +A' overlay/$file || rm overlay/$file
      done

      # The desktop's slider sets the loudness, and volume.py keeps Android's slider equal to it.
      # So Android's own does not turn the sound down a second time; at 0 it is still silent.
      file=vendor/etc/audio_policy_volumes.xml
      mkdir -p overlay/vendor/etc
      image_file vendor /etc/audio_policy_volumes.xml | sed -Ez \
        's|(stream="AUDIO_STREAM_MUSIC" deviceCategory="DEVICE_CATEGORY_SPEAKER")[[:space:]]+ref="[A-Z_]+"/>|\1><point>1,0</point><point>100,0</point></volume>|' \
        > overlay/$file
      grep -q '"DEVICE_CATEGORY_SPEAKER"><point>1,0<' overlay/$file || { echo "no media volume in $file" >&2; exit 1; }
      ${lib.optionalString (armTranslator != null) ''

        # Apps for ARM: the translator, and the lists by which the Play Store and Android pick apps.
        cp -r --no-preserve=mode,ownership ${armTranslator}/. overlay/system/
        chmod -R u=rwX,go=rX overlay/system
        chmod 755 overlay/system/bin/arm/* overlay/system/bin/arm64/*
        for file in system/system/build.prop vendor/build.prop vendor/odm/etc/build.prop; do
          image=''${file%%/*} path=/''${file#*/}
          target=overlay/vendor$path
          [ $image = vendor ] || target=overlay$path
          mkdir -p "$(dirname $target)"
          image_file $image $path | sed -E \
            -e 's/^(ro\.[a-z]+\.product\.cpu\.abilist)=x86_64,x86$/\1=x86_64,x86,arm64-v8a,armeabi-v7a,armeabi/' \
            -e 's/^(ro\.[a-z]+\.product\.cpu\.abilist32)=x86$/\1=x86,armeabi-v7a,armeabi/' \
            -e 's/^(ro\.[a-z]+\.product\.cpu\.abilist64)=x86_64$/\1=x86_64,arm64-v8a/' \
            -e 's/^ro\.dalvik\.vm\.native\.bridge=0$/ro.dalvik.vm.native.bridge=libndk_translation.so/' > $target
          grep -q '^ro\..*abilist=.*arm64-v8a' $target || { echo "no processor list in $image.img$path" >&2; exit 1; }
        done
        printf '%s\n' ro.dalvik.vm.isa.arm=x86 ro.dalvik.vm.isa.arm64=x86_64 ro.ndk_translation.version=0.2.3 \
          >> overlay/system/build.prop
      ''}

      [ ! -e /var/lib/waydroid/waydroid.cfg ] || ! grep -q '^nvidia_driver_mode' /var/lib/waydroid/waydroid.cfg ||
        ${package}/lib/waydroid-nvidia/native/dev/driver-mode verify-active
    '';
    serviceConfig = confinement // {
      Type = "dbus";
      BusName = "id.waydro.Container";
      ExecStart = "${package}/bin/waydroid container start";
      BindPaths = [ "/var/lib/waydroid" "/var/lib/waydroid-nvidia" "/var/lib/misc" data ];
    };
  };

  # Sets Android up the first time, and again for another NVIDIA module (loaded by a reboot) or
  # package.nix, because Android refuses a module it was not tested with. That takes about a
  # minute; otherwise this only compares versions and checksums. A failed test leaves
  # everything as it was; a newer driver then needs a newer package.nix.
  # It runs before every start of Android, and in advance from a timer: the download would
  # otherwise hold up the boot or a rebuild.
  systemd.services.waydroid-update = {
    description = "Set up Android and test its graphics driver";
    wants = [ gpu ];
    after = [ gpu "waydroid-binder.service" ];
    requires = [ "waydroid-binder.service" ];
    unitConfig.RequiresMountsFor = [ "/var/lib/waydroid" "/var/lib/waydroid-nvidia" ];
    path = servicePath ++ [ pkgs.aria2 pkgs.unzip ];
    script = ''
      # The timer must not end a running Android; its next start comes through here too.
      ! systemctl is-active --quiet waydroid-container.service || exit 0

      cd /var/lib/waydroid
      if [ ! -s images/system.img ] || [ "$(cat images/system.txt 2>/dev/null)" != "${android.name} ${android.sha256}" ]; then
        echo "Installing ${android.name}"
        zip=${storeCopy}
        if [ ! -e "$zip" ]; then
          zip=images/download-${android.sha256}.zip
          aria2c --dir=images --out="''${zip#images/}" --checksum=sha-256=${android.sha256} \
            --continue=true --split=4 --max-connection-per-server=4 --max-tries=40 --retry-wait=15 --lowest-speed-limit=1K \
            --file-allocation=none --no-conf=true --summary-interval=60 --console-log-level=warn ${android.url} || {
              code=$?
              [ "$code" -ne 32 ] || rm -f images/download-* # wrong checksum: do not resume it
              exit "$code"
            }
        fi
        echo "${android.sha256}  $zip" | sha256sum --check || { rm -f images/download-*; exit 1; }
        unzip -p "$zip" system.img > images/system.img.new
        # Files changed on top of one system image do not belong on another.
        rm -rf overlay_rw overlay_work images/system.txt
        mv -f images/system.img.new images/system.img
        echo "${android.name} ${android.sha256}" > images/system.txt
        rm -f images/download-*
      fi

      if [ -e /var/lib/waydroid/waydroid.cfg ]; then
        python3 ${package}/lib/waydroid-nvidia/native/packaging/native/vendor_image.py status && ready=1
      fi
      if [ -z "''${ready:-}" ]; then
        ${package}/bin/waydroid-nvidia-setup
      elif ! grep -qs ' ${package}/' lxc/waydroid/config; then
        # It names files of the package that wrote it, which may be gone.
        ${package}/bin/waydroid upgrade -o
      fi
    '';
    serviceConfig = confinement // {
      Type = "oneshot";
      BindPaths = [ "/var/lib/waydroid" "/var/lib/waydroid-nvidia" ];
      Nice = 19;
      IOSchedulingClass = "idle";
    };
  };
  systemd.timers.waydroid-update = {
    wantedBy = [ "timers.target" ];
    timerConfig.OnActiveSec = "5s";
    restartTriggers = [ package android.sha256 ]; # after a rebuild that changes them
  };

  systemd.user.services.waydroid-session = {
    description = "Waydroid session";
    partOf = [ "graphical-session.target" ];
    after = [ "graphical-session.target" ];
    serviceConfig = {
      Type = "notify"; # ready when Android has started (sandbox.patch)
      NotifyAccess = "all";
      TimeoutStartSec = 300;
      TimeoutStopSec = 30;
      KillMode = "mixed"; # Android stops before its sockets go away
      ExecStart = session;
      Slice = "session.slice"; # Android's sound passes through here: never in swap

      ProtectSystem = "strict";
      ReadWritePaths = [ sockets ];
      ProtectHome = "tmpfs";
      BindPaths = [ data "%h/.local/share/applications" ]; # one menu entry for each Android app
      InaccessiblePaths = [ "-/persist" ]; # holds the home folder too
      BindReadOnlyPaths = [ "%t/bus" "%t/pulse" "-%t/systemd/notify" "%t/wayland-1" ];
      PrivateTmp = true;
      NoNewPrivileges = true;
      ProtectKernelTunables = true;
      ProtectControlGroups = true;
      LockPersonality = true;
      RestrictSUIDSGID = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      SystemCallArchitectures = "native";
    };
  };

  # LXC makes this group when Android starts, and removes it when Android stops.
  systemd.paths.waydroid-priority = whileAndroidRuns;
  systemd.services.waydroid-priority = {
    description = "Processor thread, priority and memory for Android";
    environment = {
      ANDROID = androidGroup;
      # Shares core 6 with thread 14, which system/essential-apps.nix keeps for the desktop:
      # compilers slow down neither. Android may use the other threads too.
      THREAD = "6";
      ANDROID_CPUS = allowedCpus "system";
      # Everything else on this computer, the desktop included.
      OTHERS = builtins.toJSON (lib.genAttrs' [ "user" "system" "machine" "sandboxed" ]
        (name: lib.nameValuePair "${name}.slice" (allowedCpus name)));
    };
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./priority.py}";
      ExecStopPost = "${pkgs.python3}/bin/python3 -I ${./priority.py} unlock";
      ProtectSystem = "strict";
      ReadWritePaths = [ "/sys/fs/cgroup" ];
      ProtectHome = true;
      PrivateNetwork = true;
      NoNewPrivileges = true;
    };
  };

  systemd.paths.waydroid-volume = whileAndroidRuns;
  systemd.services.waydroid-volume = {
    description = "One volume for Android and its slider on the desktop";
    environment = {
      ANDROID = "/sys/fs/cgroup/${androidGroup}";
      SHELL_COMMAND = inAndroid [ ];
      PACTL = "${pkgs.pulseaudio}/bin/pactl";
      SOUND = "${sockets}/pulse/native";
      SOUND_USER = username;
    };
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./volume.py}";
      ProtectSystem = "strict";
      ReadWritePaths = [ "/sys/fs/cgroup" ]; # the shell joins Android's group
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = [ "AF_UNIX" ];
    };
  };

  # What plays in Android, with its buttons, among the desktop's media players.
  systemd.paths.waydroid-media = whileAndroidRuns;
  systemd.services.waydroid-media = {
    description = "Android's media on the desktop";
    environment = {
      ANDROID = "/sys/fs/cgroup/${androidGroup}";
      HELPER_COMMAND = inAndroid [ "-c" ''
        until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 1; done
        while read -r _ name value; do export "$name=$value"; done < /data/system/environ/classpath
        CLASSPATH=/system/etc/desktop-media.jar exec app_process / DesktopMedia
      '' ];
      DESKTOP_USER = username;
      GI_TYPELIB_PATH = "${pkgs.glib.out}/lib/girepository-1.0";
    };
    serviceConfig = {
      ExecStart = "${pkgs.python3.withPackages (python: [ python.dbus-python python.pygobject3 ])}/bin/python3 -I ${./media.py}";
      ProtectSystem = "strict";
      ReadWritePaths = [ "/sys/fs/cgroup" "/run/user" ]; # /run/user: album covers
      InaccessiblePaths = [ "/home" "/root" "-/persist" ];
      PrivateTmp = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = [ "AF_UNIX" ];
    };
  };

  # Android would keep running without a window. This pauses it, and stops it after 5 minutes.
  systemd.user.services.waydroid-pause = {
    description = "Pause Android while it has no window";
    wantedBy = [ "waydroid-session.service" ];
    partOf = [ "waydroid-session.service" ];
    after = [ "waydroid-session.service" ];
    environment.QUIET = "300";
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./pause.py}";
      # Never leaves Android paused, whatever ended it.
      ExecStopPost = "-${pkgs.systemd}/bin/busctl --system --auto-start=no --timeout=15 call id.waydro.Container /ContainerManager id.waydro.ContainerManager Unfreeze";
      Restart = "on-failure";
      RestartSec = 5;
    };
  };

  # The home and root folders are emptied at every boot.
  environment.persistence."/persist" = {
    directories = [
      "/var/lib/waydroid" # Android images and container configuration
      "/var/lib/waydroid-nvidia" # which driver the image was tested with
    ];
    users.${username}.directories = [{
      directory = ".local/share/waydroid"; # Android's apps and their data
      mode = "0700";
    }];
  };
}
