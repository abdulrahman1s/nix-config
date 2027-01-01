{ pkgs, username, ... }:

{
  # The persisted file may predate this policy and retain mode 0644.
  system.userActivationScripts.shell-secret-permissions.text = ''
    if [ -f "$HOME/.zsh_secrets" ] && [ ! -L "$HOME/.zsh_secrets" ]; then
      ${pkgs.coreutils}/bin/chmod 0600 "$HOME/.zsh_secrets"
    fi
    for private_dir in ".codex" ".config/opencode" ".local/share/opencode" ".local/state/opencode" ".local/share/vicinae"; do
      if [ -d "$HOME/$private_dir" ] && [ ! -L "$HOME/$private_dir" ]; then
        ${pkgs.coreutils}/bin/chmod 0700 "$HOME/$private_dir"
      fi
    done
  '';

  # Copy Fail: root on virtually any Linux
  boot.blacklistedKernelModules = [
    "algif_aead"
  ];

  security.sudo.enable = false;
  security.sudo-rs = {
    enable = true;
    wheelNeedsPassword = true;
  };

  security.polkit.enable = true;

  systemd.user.services.polkit-gnome-authentication-agent-1 = {
    description = "GNOME polkit authentication agent";
    wantedBy = [ "graphical-session.target" ];
    after = [ "graphical-session.target" ];
    serviceConfig = {
      Type = "simple";
      ExecStart = "${pkgs.polkit_gnome}/libexec/polkit-gnome-authentication-agent-1";
      Restart = "on-failure";
    };
  };
}
