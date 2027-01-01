# The everyday browser. About the presets in app.json:
#   - `host-network`: the WARP proxy and local servers on localhost.
#   - No `usb`: device nodes are granted to the desktop user only.
{ pkgs, presets, folders, ... }:

let
  mkBrave = import ./brave.nix { inherit pkgs presets; };

  # The browser runs as its own system user (separate-user.nix in Nixbox), with its
  # profile in /var/lib/sandboxed/brave: other programs of the desktop user can
  # read neither the profile nor the browser's memory.
  sharedFolders = {
    rw = map (folder: "/${folder}") folders;
    ro = [
      "/.config/dconf"
      "/.config/gtk-3.0"
      "/.config/gtk-4.0"
      "/.config/fontconfig"
      "/.local/share/fonts"
      "/.local/share/themes"
      "/.icons"
    ];
  };
  # Only for measuring in the real browser: a port here (such as 9333) lets every
  # program of the desktop user control Brave and all its logins. Back to null,
  # a rebuild and a restart of Brave when done.
  debugPort = null;
  # Whoever reaches the debugging port controls the browser, whatever user it
  # runs as. The policy also overrides the switch in brave://inspect.
  policyFile = pkgs.writeText "brave-policy.json" (builtins.toJSON {
    RemoteDebuggingAllowed = debugPort != null;
    # Stay in memory after the last window closes, so the next one opens fast.
    BackgroundModeEnabled = true;
  });
in
mkBrave {
  name = "brave";
  extraBraveArgs = [
    "--load-extension=/etc/brave-warp-extension,/etc/brave-instant-sites,/etc/kammil-browser${pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isx86_64 ",/etc/linux-rtx-vsr/extension"}"
  ] ++ pkgs.lib.optionals (debugPort != null) [
    "--remote-debugging-address=127.0.0.1"
    "--remote-debugging-port=${toString debugPort}"
  ];
  policy = policyFile;
} // {
  displayName = "Brave (Secure)";
  presets = [ "separate-user-portals" ]; # belongs to separateUser
  # The key for the browser runs this before other programs (URGENT in
  # config/niri/binds.kdl), which a Brave that is not running must not inherit.
  # A paused Brave (pause.nix) would not answer.
  beforeStart = "compgen -G '/sys/fs/cgroup/sandboxed.slice/sandboxed-brave@*' >/dev/null || ${pkgs.util-linux}/bin/chrt --other --pid 0 $$ || true; echo resume | ${pkgs.coreutils}/bin/timeout 3 ${pkgs.socat}/bin/socat -t 2 - UNIX-CONNECT:/run/brave-pause.sock >/dev/null 2>&1";
  separateUser = {
    shared = sharedFolders;
    extraGroups = [ "sandbox-security-keys" ]; # made by Nixbox for the u2f preset
    # Links and new windows go straight to a running Brave. The folders are those
    # of brave.nix.
    handoff = {
      profile = "/.config/BraveSoftware/Brave-Origin-Nightly";
      inside = "/run/brave-singleton";
      outside = "/.config/BraveSoftware/Brave-Origin-Nightly/.singleton-tmp";
    };
    allowedArgs = [
      "--incognito"
      "--new-window"
      "--no-startup-window" # brave-ready.service in module.nix
      "--app=https?://.+" # web apps (config/niri/launch-webapp)
      "--app-id=[a-p]{32}"
      "--profile-directory=(Default|Profile [0-9]{1,3})"
      "about:blank"
    ];
  };
}
