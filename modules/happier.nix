{ isMac, lib, pkgs, username, ... }:

# Happier: run Claude Code and Codex sessions here and steer them from the
# phone apps, desktop app or cloud.happier.dev. The daemon on this computer
# starts and runs the agents; clients reach it through the Happier Cloud relay
# (api.happier.dev, plain HTTPS behind Cloudflare). Session content is
# end-to-end encrypted with keys made on the user's devices, so the relay only
# sees routing and usage metadata.
#
# One-time setup after activation: run `happier auth login` and approve it in
# the phone app. Credentials and the machine key live in ~/.happier
# (persisted, system/impermanence.nix).
let
  # Installed from added-apps/happier; this adds what it needs around it.
  happier = pkgs.addedApps.happier;
in
{
  # tmux hosts Happier's "unified terminal" Claude sessions (enabled in the
  # Happier app's Claude settings). There Happier owns the terminal, so
  # questions and permission prompts show in the terminal and in the app at
  # once. Without it, a terminal session's AskUserQuestion hook waits for the
  # app and the TUI hangs on "running PreToolUse hook".
  users.users.${username}.packages = [ pkgs.tmux ];

  # Mirrors the unit `happier service install` writes, but runs the daemon
  # from the Nix package: the upstream unit would instead download its own
  # JavaScript runtime into ~/.happier/tools.
  systemd.user.services.happier-daemon = {
    description = "Happier daemon";
    wantedBy = [ "default.target" ];
    unitConfig = {
      ConditionUser = username;
    } // lib.optionalAttrs (!isMac) {
      # Without the persisted mount the machine key would be written to the
      # rolled-back home and the computer would need pairing on every boot.
      AssertPathIsMountPoint = "%h/.happier";
    };
    # Spawned agents need the same CLIs as a login shell (`claude`, `codex`,
    # git, …), not the minimal systemd user PATH. Upstream also puts procps,
    # ripgrep, bubblewrap and socat on the daemon's PATH.
    path = [
      "/run/wrappers"
      "/etc/profiles/per-user/${username}"
      "/run/current-system/sw"
      pkgs.git
      pkgs.procps
      pkgs.ripgrep
      pkgs.bubblewrap
      pkgs.socat
      # The daemon picks the unified-terminal host and checks for tmux itself.
      pkgs.tmux
    ];
    environment = {
      HAPPIER_DAEMON_STARTUP_SOURCE = "background-service";
      HAPPIER_NO_BROWSER_OPEN = "1";
      # Until the computer is signed in, wait for credentials instead of
      # exiting, so the daemon comes up by itself after `happier auth login`.
      HAPPIER_DAEMON_WAIT_FOR_AUTH = "1";
      HAPPIER_DAEMON_WAIT_FOR_AUTH_TIMEOUT_MS = "0";
    };
    serviceConfig = {
      ExecStart = "${happier}/bin/happier daemon start-sync";
      WorkingDirectory = "%h";
      # Agent sessions are detached children; restarting the daemon (or
      # activating a new generation) must not kill them.
      KillMode = "process";
      ManagedOOMPreference = "avoid";
      Restart = "on-failure";
      RestartSec = 2;
    };
  };
}
