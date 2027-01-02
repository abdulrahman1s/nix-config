# AirDrop on the MacBook. Omdrop does it with the Wi-Fi card itself (Aurora packages it, and its kernel
# has the driver), and linux-island shows it: drag something onto the island to send it.
#
# While receiving, everyone near can send files to ~/Downloads and nobody is asked first. The island
# does it for ten minutes, or all the time with `airdrop_always` in its settings, which are not here:
# ~/.config/linux-island/config.toml.
{ config, hostname, lib, pkgs, username, ... }:

{
  aurora.awdl = {
    enable = true;
    createAtBoot = true; # only the interface: it is silent until something is sent or received
  };

  services.linux-island.airDrop.enable = true;

  # The certificate with which this computer sends and receives. Omdrop's own command makes it, and
  # the island does not use that one. Without it no iPhone is woken or found.
  systemd.user.services.airdrop-identity = {
    description = "Create the certificate for AirDrop";
    wantedBy = [ "default.target" ];
    unitConfig = {
      ConditionUser = username;
      ConditionPathExists = "!%h/.omdrop/keys/certificate.self-signed.pem";
    };
    path = [ pkgs.openssl ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${lib.getExe pkgs.python3} ${config.aurora.awdl.package}/share/omdrop/receiver/bin/identity.py ensure-self-signed --name ${hostname}";
    };
  };

  # Only for the receiver, and only over AirDrop's own link.
  networking.firewall.interfaces.awdl0.allowedTCPPorts = [ 8771 ];

  environment.systemPackages = [
    (pkgs.makeDesktopItem {
      name = "airdrop-receive";
      desktopName = "Receive with AirDrop";
      comment = "Let devices near you send files, or stop it";
      exec = "${lib.getExe config.services.linux-island.package} msg airdrop";
      icon = "folder-download";
      categories = [ "Network" "FileTransfer" ];
    })
  ];
}
