# Covers of what Brave plays, for noctalia and the island. Brave announces them as
# files that the desktop user cannot read, as it runs as its own user (sandbox.nix).
{ pkgs, ... }:

let
  home = "/var/lib/sandboxed/brave";
in
{
  systemd.services.brave-covers = {
    description = "Show the desktop the covers of what Brave plays";
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      # `separateUser.handoff` in sandbox.nix has both folders too.
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./covers.py} ${home}/.config/BraveSoftware/Brave-Origin-Nightly/.singleton-tmp /run/brave-singleton";
      User = "sandboxed-brave";
      Group = "users"; # may read the copies
      RuntimeDirectory = "brave-singleton";
      RuntimeDirectoryMode = "0750";
      UMask = "0027";
      ReadWritePaths = [ home ];
      Restart = "on-failure";
      RestartSec = 5;
      MemoryMax = "64M";
      CapabilityBoundingSet = "";
      DevicePolicy = "closed";
      LockPersonality = true;
      NoNewPrivileges = true;
      PrivateDevices = true;
      PrivateNetwork = true;
      PrivateTmp = true;
      ProcSubset = "pid";
      ProtectClock = true;
      ProtectControlGroups = true;
      ProtectHome = true;
      ProtectHostname = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      ProtectProc = "invisible";
      ProtectSystem = "strict";
      RestrictAddressFamilies = "none";
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      SystemCallArchitectures = "native";
      SystemCallFilter = [ "@system-service" "~@privileged @resources" ];
    };
  };
}
