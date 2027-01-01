# Brave stays in memory without windows (brave-ready in module.nix), where its
# pages and extensions would go on using the processor. It is paused meanwhile:
# no processor time at all, and awake again within milliseconds. Until then it
# also gets no notifications and does not sync.
#
# sandbox.nix wakes it before every start.
{ pkgs, username, ... }:

let
  python = "${pkgs.python3}/bin/python3 -I";
in
{
  systemd.sockets.brave-pause = {
    description = "Pause Brave while it has no window";
    wantedBy = [ "sockets.target" ];
    listenStreams = [ "/run/brave-pause.sock" ];
    socketConfig = {
      SocketUser = username;
      SocketMode = "0600";
    };
  };

  systemd.services.brave-pause = {
    description = "Pause Brave while it has no window";
    serviceConfig = {
      ExecStart = "${python} ${./pause-service.py}";
      # However it ended, Brave must not stay paused.
      ExecStopPost = pkgs.writeShellScript "wake-brave" ''
        for group in /sys/fs/cgroup/sandboxed.slice/sandboxed-brave@*.service; do
          [ ! -d "$group" ] || echo 0 > "$group/cgroup.freeze"
        done
      '';
      # Opening a window waits for it, also on a busy computer.
      CPUSchedulingPolicy = "rr";
      CPUSchedulingPriority = 1;
      StandardInput = "socket";
      StandardOutput = "journal";
      StandardError = "journal";
      Restart = "on-failure";
      # Being root is enough to write to the control group.
      CapabilityBoundingSet = "";
      DevicePolicy = "closed";
      LockPersonality = true;
      MemoryDenyWriteExecute = true;
      NoNewPrivileges = true;
      PrivateDevices = true;
      PrivateNetwork = true;
      PrivateTmp = true;
      ProtectClock = true;
      ProtectHome = true;
      ProtectHostname = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      ProtectSystem = "strict";
      RestrictAddressFamilies = [ "AF_UNIX" ];
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      SystemCallArchitectures = "native";
      SystemCallFilter = [ "@system-service" "~@resources" ];
    };
  };

  # The same for the service that asks Brave for the window (from Nixbox).
  systemd.services.nixbox-handoff-brave.serviceConfig = {
    CPUSchedulingPolicy = "rr";
    CPUSchedulingPriority = 1;
  };

  # At shutdown the service above stops first and wakes Brave, which then has the
  # time to save its session.
  systemd.services."sandboxed-brave@".before = [ "brave-pause.service" ];

  systemd.user.services.brave-pause-watch = {
    description = "Tell when Brave has no window";
    unitConfig.ConditionUser = username;
    wantedBy = [ "niri.service" ];
    partOf = [ "niri.service" ];
    after = [ "niri.service" ];
    serviceConfig = {
      ExecStart = "${python} ${./pause-watch.py}";
      Restart = "on-failure";
      RestartSec = 5;
    };
  };
}
