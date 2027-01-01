{ pkgs, username, ... }:

{
  xdg.mime.defaultApplications."x-scheme-handler/stremio" = "com.sandboxed.stremio.desktop";

  # Links of Stremio's default addons, one per line. Secret because a link can
  # hold a debrid service's key.
  age.secrets.stremio-addons = {
    file = ../../secrets/stremio-addons.age;
    owner = username;
    mode = "0400";
  };

  system.userActivationScripts.stremio-data.text = ''
    ${pkgs.coreutils}/bin/install -d -m 0700 \
      "$HOME/.config/stremio-web" \
      "$HOME/.cache/stremio-web" \
      "$HOME/.pki/nssdb" \
      "$HOME/.stremio-server"

    if [ ! -e "$HOME/Downloads" ]; then
      ${pkgs.coreutils}/bin/install -d -m 0755 "$HOME/Downloads"
    fi
  '';
}
