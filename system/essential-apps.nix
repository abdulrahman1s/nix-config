# Keeps the desktop responsive under load: niri, the browser, the file manager
# and the terminal may use every CPU thread, everything else all but one, and
# their memory never goes to swap.
#
# The limits sit on whole slices, so the essential apps run in session.slice
# (the browser in sandboxed.slice) and everything else stays in the others.
# A program inherits the limits of what starts it, including one that the file
# manager opens. Kernel threads are not limited.
{ isMac, lib, pkgs, username, ... }:

let
  # Thread 14 is reserved (`lscpu -e`). It shares core 6, not core 7, which
  # services/idle-update.nix builds on. On the Mac it is one of ten fast cores.
  otherCpus = if isMac then "0-12" else "0-13 15";

  restricted.sliceConfig.AllowedCPUs = otherCpus;

  # Nautilus' own D-Bus files start it in app.slice.
  nautilusDbus = pkgs.runCommandLocal "nautilus-dbus-services" { } ''
    mkdir -p "$out/share/dbus-1/services"
    for name in org.gnome.Nautilus org.freedesktop.FileManager1; do
      printf '%s\n' '[D-BUS Service]' "Name=$name" \
        'Exec=${pkgs.coreutils}/bin/false' 'SystemdService=nautilus.service' \
        > "$out/share/dbus-1/services/$name.service"
    done
  '';
in
{
  # With NAUTILUS_PERSIST (below), Nautilus keeps one hidden window built in
  # advance: a new one takes 30 ms instead of 70 ms, the first after login 50 ms
  # instead of 450 ms. If the patch no longer applies, it can simply be dropped.
  nixpkgs.overlays = [
    (_: prev: {
      nautilus = prev.nautilus.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./nautilus-spare-window.patch ];
      });
    })
  ];

  systemd.slices = {
    system = restricted; # services, nix builds, containers
    machine = restricted; # virtual machines
  };

  # Logins outside the desktop's user manager, such as SSH.
  systemd.units."session-.scope" = {
    overrideStrategy = "asDropin";
    text = ''
      [Scope]
      AllowedCPUs=${otherCpus}
    '';
  };

  # User managers get no cpuset controller by default, and would ignore the
  # AllowedCPUs below. A running one only notices after a new login.
  systemd.services."user@".serviceConfig = {
    Delegate = "cpuset";
    LimitRTPRIO = 1; # for niri below, new shells and the keys that open apps
  };

  # A free thread is not enough: under full load the scheduler left niri queued
  # behind compilers on busy threads, handling input up to 55 ms late. With
  # realtime priority it goes first on any thread. Only its main thread gets it:
  # -R keeps the programs it starts at normal priority. The leading "-" lets the
  # desktop start even if this fails.
  systemd.user.services.niri.serviceConfig.ExecStartPost =
    "-${pkgs.util-linux}/bin/chrt --rr --reset-on-fork --pid 1 $MAINPID";

  systemd.user.slices = {
    app = restricted; # apps, and the shells inside the terminal
    background = restricted;
    user = restricted; # rootless containers
    session.sliceConfig.MemorySwapMax = "0";
  };

  # The browser's unit comes from Nixbox (added-apps/brave-origin).
  systemd.services."sandboxed-brave@".serviceConfig.MemorySwapMax = "0";

  # Only the terminal itself: Ghostty puts each shell, and so every compiler,
  # in a scope of its own, which systemd places in app.slice.
  #
  # Large memory pages, as for niri (modules/desktop.nix): each new shell starts
  # as a copy of Ghostty, and at 1.2 GB dropping that copy took 40 ms.
  systemd.user.units."app-com.mitchellh.ghostty.service" = {
    overrideStrategy = "asDropin";
    text = ''
      [Service]
      Slice=session.slice
      Environment=GLIBC_TUNABLES=glibc.malloc.hugetlb=1
    '';
  };

  systemd.user.services.nautilus = {
    description = "File manager";
    wantedBy = [ "niri.service" ];
    after = [ "niri.service" ];
    partOf = [ "niri.service" ];
    # Keep the session's PATH for the programs it opens.
    enableDefaultPath = false;
    # Without this it quits 12 seconds after its last window closes, and the next
    # window takes 0.7 s.
    environment.NAUTILUS_PERSIST = "1";
    serviceConfig = {
      Type = "dbus";
      BusName = "org.gnome.Nautilus";
      Restart = "always"; # also after `nautilus -q` or a kill
      RestartSec = 1;
      ExecStart = "${pkgs.nautilus}/bin/nautilus --gapplication-service";
      Slice = "session.slice";
    };
  };

  # The first file found for a name wins, and both places hold Nautilus' own.
  services.dbus.packages = lib.mkBefore [ nautilusDbus ];
  users.users.${username}.packages = [ (lib.hiPrio nautilusDbus) ];
}
