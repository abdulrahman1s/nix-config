{ pkgs, username, lanInterface, ... }:
let
  # ── Dynamic download balancer ─────────────────────────────
  # The focused window's app gets download priority and may use the whole link.
  # Everything else (unfocused apps and system services such as nix-daemon) shares
  # the rest: it keeps a small guaranteed share and is capped at 75% of the link.
  # So a focused Steam download runs at full speed, drops to 75% when you look
  # away, and a focused Brave takes bandwidth from it as soon as it needs some.

  # Measured 63.5 Mbit/s down on 2026-11-16 (two speedtest-go runs, Telecom Egypt).
  # Downloads can only be prioritized here if they queue here, so shape a little
  # below the line rate. Re-measure after a plan change; set too high, the ISP's
  # queue fills first and priorities stop working.
  downlinkKbit = 58000;
  foregroundKbit = downlinkKbit * 90 / 100;
  backgroundKbit = downlinkKbit - foregroundKbit;
  backgroundCeilKbit = downlinkKbit * 75 / 100;

  # Fourth byte of the conntrack/packet mark; Tailscale uses 0xff0000 and WARP 0x100cf.
  mark = "0x01000000";

  # Sources on the local network are not limited by the internet link.
  exemptSources = [
    "10.0.0.0/8"
    "172.16.0.0/12"
    "192.168.0.0/16"
    "169.254.0.0/16"
    "fe80::/10"
    "fc00::/7"
  ];

  # X11 windows report xwayland-satellite's pid, so their app is found by process
  # name: the window's app_id itself, plus the names listed for a matching rule.
  x11Rules = [
    # Steam games run inside Steam's cgroup; their windows are steam_app_<id>.
    { appId = "^steam_app_[0-9]+$"; processes = [ "steam" ]; }
  ];

  daemon = pkgs.writeTextFile {
    name = "net-balancer";
    executable = true;
    text = builtins.replaceStrings [ "@python3@" ] [ "${pkgs.python3}" ]
      (builtins.readFile ./net-balancer.py);
  };

  args = pkgs.lib.escapeShellArgs ([
    "--wan" lanInterface
    "--ifb" "ifb-netbal"
    "--rate-kbit" (toString downlinkKbit)
    "--fg-rate-kbit" (toString foregroundKbit)
    "--bg-rate-kbit" (toString backgroundKbit)
    "--bg-ceil-kbit" (toString backgroundCeilKbit)
    "--mark" mark
    "--x11-rules" (builtins.toJSON x11Rules)
  ] ++ builtins.concatMap (cidr: [ "--exempt" cidr ]) exemptSources);
in
{
  # The ifb module otherwise creates unused ifb0 and ifb1; the service makes its own.
  boot.extraModprobeConfig = ''
    options ifb numifbs=0
  '';

  systemd.services.net-balancer = {
    description = "Give the focused window's app download priority";
    wantedBy = [ "multi-user.target" ];
    bindsTo = [ "sys-subsystem-net-devices-${lanInterface}.device" ];
    after = [ "sys-subsystem-net-devices-${lanInterface}.device" "network.target" ];
    path = [ pkgs.iproute2 pkgs.nftables ];

    serviceConfig = {
      # Runs as the user to read the niri socket and the user's /proc entries;
      # CAP_NET_ADMIN is the only privilege, for tc, ip, and nft.
      User = username;
      Group = "users";
      AmbientCapabilities = [ "CAP_NET_ADMIN" ];
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      # Non-fatal: the kernel also loads these on demand; this just front-loads them.
      ExecStartPre = "-+${pkgs.kmod}/bin/modprobe -a ifb sch_htb sch_fq_codel sch_ingress cls_fw cls_flower cls_matchall act_ctinfo act_mirred act_gact nft_socket nft_ct";
      ExecStart = "${daemon} run ${args}";
      # The daemon removes its shaping on exit; this also covers a crash or kill.
      ExecStopPost = "${daemon} cleanup ${args}";
      Restart = "on-failure";
      RestartSec = 10;

      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = "read-only"; # connecting to the niri socket needs no write access
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      ProtectControlGroups = true; # cgroups are only looked up, never changed
      ProtectClock = true;
      ProtectHostname = true;
      LockPersonality = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      RestrictNamespaces = true;
      SystemCallArchitectures = "native";
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" "AF_INET" "AF_INET6" ];
    };
  };
}
