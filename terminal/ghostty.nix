{ pkgs, username, config, ... }:

let
  homeDir = config.users.users.${username}.home;

  # Starts zsh before all normal programs, on any CPU thread: on a busy computer
  # the prompt took three times as long. shell.nix ends that once the shell is
  # ready, and what the shell starts never gets it. Named zsh, by which Ghostty
  # recognizes the shell. Without the permission (LimitRTPRIO in
  # system/essential-apps.nix) zsh starts as usual.
  urgentZsh = pkgs.runCommandCC "urgent-zsh" { } ''
    mkdir -p $out/bin
    $CC -O2 -Wall -Werror -o $out/bin/zsh ${pkgs.writeText "urgent-zsh.c" ''
      #define _GNU_SOURCE
      #include <sched.h>
      #include <stdlib.h>
      #include <unistd.h>

      int main(int argc, char **argv) {
        struct sched_param priority = { .sched_priority = 1 };
        if (sched_setscheduler(0, SCHED_RR | SCHED_RESET_ON_FORK, &priority) == 0)
          setenv("URGENT_ZSH", "1", 1);
        execv("/run/current-system/sw/bin/zsh", argv);
        return 127;
      }
    ''}
  '';
in
{
  # Included by config/ghostty/config.
  environment.etc."ghostty/shell".text = "command = /etc/ghostty/zsh\n";
  # Not the store path: a Ghostty that has run for weeks would lose it to a
  # clean-up of old generations.
  environment.etc."ghostty/zsh".source = "${urgentZsh}/bin/zsh";

  # Ghostty asks before closing a terminal until its shell has shown a prompt, a
  # few tenths of a second after the window. The patch stops that for a shell in
  # which nothing was typed yet; one that runs a program still asks. If it no
  # longer applies, see whether `needsConfirmQuit` upstream covers this now.
  nixpkgs.overlays = [
    (_: prev: {
      ghostty = prev.ghostty.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./ghostty-close-untouched.patch ];
      });
    })
  ];

  # Symlink ghostty's shipped systemd user service & D-Bus service
  # (same approach as home-manager)
  system.activationScripts.ghosttySystemd = {
    deps = [ "users" ];
    text = ''
      mkdir -p "${homeDir}/.config/systemd/user/graphical-session.target.wants"
      chown -R ${username}:users "${homeDir}/.config/systemd/user"
      ln -sfn "${pkgs.ghostty}/share/systemd/user/app-com.mitchellh.ghostty.service" \
        "${homeDir}/.config/systemd/user/app-com.mitchellh.ghostty.service"
      ln -sfn "../app-com.mitchellh.ghostty.service" \
        "${homeDir}/.config/systemd/user/graphical-session.target.wants/app-com.mitchellh.ghostty.service"
      chown -Rh ${username}:users "${homeDir}/.config/systemd/user"
    '';
  };

  services.dbus.packages = [ pkgs.ghostty ];
}
