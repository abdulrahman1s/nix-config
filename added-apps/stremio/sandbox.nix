# What app.json cannot say; Nixbox joins the two.
{ config, lib, pkgs, ... }:

let
  addonLinks = config.age.secrets.stremio-addons.path;

  # Stremio Web plays through the streaming server on 127.0.0.1. Without this
  # the browser asks for permission again whenever the profile is new.
  browserPolicy = pkgs.writeText "stremio-policy.json" (builtins.toJSON {
    LoopbackNetworkAllowedForUrls = [ "https://web.stremio.com" ];
  });
in
{
  configDir = "stremio-web"; # not kept across reboots
  wmClass = "stremio";
  extraPackages = [ pkgs.cosmic-files ];
  homeBinds.rw = [
    "/.cache/stremio-web"
    "/.pki/nssdb"
    "/.stremio-server"
  ];
  extraPerms =
    { sloth, ... }:
    {
      # The one host port Stremio may reach: the WARP proxy (services/cloudflare.nix
      # and warpPort in package.nix). After nixpak's own
      # "none", which would close it again.
      pasta.args = lib.mkAfter [ "--tcp-ns" "40000" ];
      bubblewrap.bind.ro = [
        addonLinks
        [ (toString browserPolicy) "/etc/brave/policies/managed/stremio.json" ]
      ];
      bubblewrap.env = {
        STREMIO_ADDONS = addonLinks;
        XDG_CONFIG_HOME = sloth.concat' sloth.homeDir "/.config/stremio-web";
        XDG_CACHE_HOME = sloth.concat' sloth.homeDir "/.cache/stremio-web";
        MANGOHUD = "0";
        MANGOHUD_DLSYM = "0";
        SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
      };
    };
}
