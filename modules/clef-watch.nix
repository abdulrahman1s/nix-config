# Desktop notifications for unusual activity: runaway disk writes, crash loops,
# overheating, new kinds of errors, a system that got worse after an update, and
# signs of a break-in. clef-watch.py says what is looked at and what leaves the
# computer; the Worker it asks once an hour is cloudflare/clef.
#
#   journalctl -u clef-watch    every finding, also those judged harmless
{ config, pkgs, username, ... }:

let
  script = pkgs.writers.writePython3Bin "clef-watch" { doCheck = false; } (builtins.readFile ./clef-watch.py);

  hardening = {
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectControlGroups = true;
    ProtectClock = true;
    RestrictNamespaces = true;
    RestrictSUIDSGID = true;
    RestrictRealtime = true;
    LockPersonality = true;
    MemoryDenyWriteExecute = true;
    SystemCallArchitectures = "native";
    Nice = 10;
    MemoryMax = "300M";
    Restart = "always";
    RestartSec = 60;
  };
in
{
  age.secrets.clef-token.file = ../secrets/clef-token.age;

  users.groups.clef-watch = { };

  # Root, because only root sees which program owns a port, and so that a program
  # of the desktop user can neither stop it nor teach it that an intruder is
  # normal. It can read everything but write only its own two folders.
  systemd.services.clef-watch = {
    description = "Watch for unusual activity";
    wantedBy = [ "multi-user.target" ];
    path = [ config.systemd.package ];
    environment = {
      WATCH_USER = username;
      CLEF_URL = "https://abdulrahman1s-clef.citizen6775.workers.dev";
    };
    serviceConfig = hardening // {
      ExecStart = "${script}/bin/clef-watch";
      LoadCredential = "token:${config.age.secrets.clef-token.path}";
      Group = "clef-watch";
      StateDirectory = "clef-watch";
      StateDirectoryMode = "0700";
      RuntimeDirectory = "clef-watch";
      RuntimeDirectoryMode = "0750";
      RuntimeDirectoryPreserve = true;
      UMask = "0027";
      ProtectHome = "read-only";
      CapabilityBoundingSet = [ "CAP_SYS_PTRACE" "CAP_DAC_READ_SEARCH" ];
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
    };
  };

  systemd.services.clef-watch-notify = {
    description = "Show unusual activity on the desktop";
    wantedBy = [ "multi-user.target" ];
    after = [ "clef-watch.service" ];
    path = [ pkgs.libnotify ];
    environment.WATCH_USER = username;
    serviceConfig = hardening // {
      ExecStart = "${script}/bin/clef-watch --notify";
      User = username;
      SupplementaryGroups = [ "clef-watch" ];
      RuntimeDirectory = "clef-watch-notify";
      RuntimeDirectoryPreserve = true;
      ProtectHome = "tmpfs";
      BindPaths = [ "-/run/user" ];
      PrivateNetwork = true;
      RestrictAddressFamilies = "AF_UNIX";
      CapabilityBoundingSet = "";
    };
  };
}
