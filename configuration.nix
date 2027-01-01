{ username, ... }:

{
  imports =
    [
      ./hardware-configuration.nix
      ./packages.nix
      ./services

      # Feature modules
      ./modules/gaming.nix
      ./modules/s4mp.nix
      ./modules/desktop.nix
      ./modules/development.nix
      ./modules/ios.nix
      ./modules/remote-control.nix
      ./modules/niri-dynamic-float.nix
      ./modules/vicinae.nix
      ./modules/semantic-search.nix
      ./modules/net-balancer.nix
      ./modules/task-window.nix
      ./modules/iclip.nix
      ./modules/linux-snitch.nix
      ./modules/clef-watch.nix
      ./modules/steam-updates.nix
      ./modules/nixbox.nix
      ./modules/happier.nix
      ./modules/kammil.nix

      # System
      ./system/common.nix
      ./system/audio.nix
      ./system/bluetooth.nix
      ./system/dns.nix
      ./system/graphics.nix
      ./system/networking.nix
      ./system/security.nix
      ./system/security-key.nix
      ./system/optimization.nix
      ./system/essential-apps.nix
      ./system/impermanence.nix
      ./system/recovery.nix
      ./system/users.nix

      # Terminal & shell
      ./terminal/shell.nix
      ./terminal/packages.nix
      ./terminal/dotfiles.nix
      ./terminal/skills.nix
      ./terminal/ghostty.nix

      # Sandboxed applications
    ];

  # Keep enough rollback entries without letting copied kernels/initrds fill EFI.
  boot.loader.limine.maxGenerations = 10;

  users.users.${username}.extraGroups = [ "openrazer" ];

  # Fixes Gnome Display Manager fails to login until Wi-Fi connection is established.
  # SEE: https://discourse.nixos.org/t/gnome-display-manager-fails-to-login-until-wi-fi-connection-is-established/50513/14
  systemd.services."getty@tty1".enable = false;
  systemd.services."autovt@tty1".enable = false;




  # This value determines the NixOS release from which the default
  # settings for stateful data, like file locations and database versions
  # on your system were taken. It‘s perfectly fine and recommended to leave
  # this value at the release version of the first install of this system.
  # Before changing this value read the documentation for this option
  # (e.g. man configuration.nix or on https://nixos.org/nixos/options.html).
  system.stateVersion = "23.11"; # Did you read the comment?
}
