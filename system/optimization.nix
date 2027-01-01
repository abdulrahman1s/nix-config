# Performance, storage, and general system optimizations. The Mac keeps Aurora's kernel.
{ inputs, isMac, lib, pkgs, ... }:

let
  # ── Sysctl tunables (grouped by subsystem) ───────────────
  memSysctl = {
    # zram-only swap: high swappiness is safe — zram is in-RAM compression
    # so there's no I/O penalty; a low value wastes allocated zram capacity.
    "vm.swappiness" = 150;
    # Disable swap readahead: zram has no seek penalty.
    "vm.page-cluster" = 0;
    # Reclaim dentries/inodes more aggressively (default 100).
    "vm.vfs_cache_pressure" = 50;
    # Required by some Proton/Wine games (Hogwarts Legacy, Star Citizen, modded titles).
    "vm.max_map_count" = 2147483642;
    # CachyOS-style writeback: fixed bytes (predictable on any RAM size) + longer
    # flush interval. Reduces NVMe write amplification vs. the percent-based defaults.
    "vm.dirty_bytes" = 268435456; # 256 MiB foreground threshold
    "vm.dirty_background_bytes" = 134217728; # 128 MiB background threshold
    "vm.dirty_writeback_centisecs" = 1500; # flush every 15s (default 5s)
  };

  netSysctl = {
    # Avoid TCP slow-start after brief idle (HTTP keep-alive).
    "net.ipv4.tcp_slow_start_after_idle" = 0;
    # Probe for PMTU blackholes; fall back to smaller MSS.
    "net.ipv4.tcp_mtu_probing" = 1;
    # TCP Fast Open, client-side only.
    "net.ipv4.tcp_fastopen" = 1;
    # BBR congestion control + fq qdisc — better throughput/latency than cubic.
    "net.ipv4.tcp_congestion_control" = "bbr";
    "net.core.default_qdisc" = "fq";
  };

  fsSysctl = {
    # IDEs and Docker need many watches.
    "fs.inotify.max_user_watches" = 524288;
    "fs.inotify.max_user_instances" = 1024;
  };

  miscSysctl = {
    # Disable NMI watchdog — saves power and reduces interrupts on desktops.
    "kernel.nmi_watchdog" = 0;
    # Full SysRq (excl. memory dumps) so REISUB can recover a wedged system.
    "kernel.sysrq" = 244;
    # Programs cannot attach to or read the memory of others of the same user.
    # Debuggers can still trace what they start; attaching to something that
    # already runs takes sudo. Not 2: it breaks Wine's ReadProcessMemory, and a
    # program can get around it with a user namespace for its own children.
    "kernel.yama.ptrace_scope" = 1;
  };

in
{
  # Assemble modules with the same nixpkgs that builds the pinned kernel.
  # Newer assemblers require modules.cer, which this kernel does not produce.
  nixpkgs.overlays = lib.optionals (!isMac) [
    (_final: _prev: {
      aggregateModules =
        inputs.nix-cachyos-kernel.inputs.nixpkgs.legacyPackages.${pkgs.stdenv.hostPlatform.system}.aggregateModules;
    })
  ];

  # ── Nix Store ────────────────────────────────────────────
  nix = {
    # Hard-link identical store paths on a timer (avoids per-install slowdown).
    optimise = {
      automatic = true;
      dates = [ "03:45" ];
    };
    gc.automatic = false;
  };

  # The pinned CachyOS overlay evaluates against its own nixpkgs source. It is
  # otherwise build-only and manual GC can remove it, forcing every
  # later evaluation to download the same ~40 MiB archive again.
  system.extraDependencies = lib.optionals (!isMac) [
    inputs.nix-cachyos-kernel.inputs.nixpkgs.outPath
  ];

  # ── Kernel / Boot ───────────────────────────────────────
  boot = {
    # Favor short interactive bursts when CPU-heavy work fills every core.
    # Hardware configuration selects the default CachyOS variant, so this
    # deliberately replaces only that kernel choice.
    kernelPackages = lib.mkIf (!isMac) (lib.mkForce pkgs.cachyosKernels.linuxPackages-cachyos-bore-x86_64-v3);
    kernel.sysctl = memSysctl // netSysctl // fsSysctl // miscSysctl;
    kernelModules = [ "ntsync" ]; # Native NT synchronization for modern Wine/Proton.
    kernelParams = [
      "transparent_hugepage=madvise" # Hugepages only when apps opt in.
      "zswap.enabled=0" # Avoid stacking zswap in front of the zram swap device.
    ];
    tmp = {
      useTmpfs = true; # /tmp in RAM — avoids SSD writes, speeds up builds
      tmpfsSize = "50%"; # Leaves headroom; zram is the real safety net under pressure.
    };
  };

  # ── zram (compressed swap in RAM) ───────────────────────
  zramSwap = {
    enable = true;
    memoryPercent = 100;
    algorithm = "zstd";
    priority = 100;
  };

  # ── Services ────────────────────────────────────────────
  services = {
    # SSD / filesystem maintenance
    fstrim.enable = true;
    btrfs.autoScrub = {
      enable = true;
      interval = "monthly";
    };

    # Auto nice/ionice for known apps using CachyOS's rule set. Keeps the desktop
    # responsive when background work (builds, indexers, downloads) competes for CPU/IO.
    ananicy = {
      enable = true;
      package = pkgs.ananicy-cpp;
      rulesProvider = pkgs.ananicy-rules-cachyos;
      # It moves every realtime program (niri, new shells, Android's screen) out of its
      # control group, and so past the limits and priorities set there: the reserved threads of
      # essential-apps.nix, Waydroid's sandbox. Only kernels with RT_GROUP_SCHED need that.
      settings.cgroup_realtime_workaround = lib.mkForce false;
    };

    # Early OOM — kills heaviest process before kernel OOM locks the system.
    earlyoom = {
      enable = true;
      freeMemThreshold = 5; # act when <5 % RAM free
      freeSwapThreshold = 10; # act when <10 % swap free
      enableNotifications = true;
    };

    # Journal size cap
    journald.settings.Journal = {
      SystemMaxUse = "1G";
      MaxRetentionSec = "14d";
    };
  };

  # ── Security ulimits ────────────────────────────────────
  # Raise open-file limits so Docker, browsers, IDEs don't hit the 1024 default.
  security.pam.loginLimits = [
    { domain = "*"; type = "soft"; item = "nofile"; value = "65536"; }
    { domain = "*"; type = "hard"; item = "nofile"; value = "131072"; }
  ];
}
