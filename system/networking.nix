{ hostname, lanAddress, lanInterface, ... }: {
  age = {
    # Root and home are wiped on every boot (impermanence), so the early-boot
    # agenix identity lives on the /persist subvolume — mounted neededForBoot=true
    # in initrd, so it is readable when agenix decrypts (~2.7s, before /home).
    # Only root may read the identity: never list a key under /home, which every
    # program of the desktop user could use to decrypt the secrets.
    identityPaths = [ "/persist/root/.ssh/agenix_ed25519" ];
  };

  networking = {
    hostName = hostname;
    networkmanager = {
      enable = true;
      connectionConfig."802-3-ethernet.wake-on-lan" = "64"; # 64 = magic packet
    };
    # ── Static LAN IP ────────────────────────────────────────
    # Fixed address so iPhone Shortcuts can hit a predictable IP.
    networkmanager.ensureProfiles.profiles.wired-static = {
      connection = {
        id = "Wired Static";
        type = "ethernet";
        interface-name = lanInterface;
        autoconnect = "true";
      };
      ipv4 = {
        method = "manual";
        address1 = "${lanAddress}/24,192.168.1.1";
        ignore-auto-dns = "true";
      };
      ipv6 = {
        method = "auto";
        ignore-auto-dns = "true";
      };
      "802-3-ethernet" = {
        wake-on-lan = "64"; # 64 = magic packet
      };
    };

    firewall = {
      enable = true;
      allowedUDPPorts = [ 7788 ];
      # 8890 = simstream page/controls, 8189 = simstream WebRTC video (UDP, TCP fallback)
      interfaces.${lanInterface} = {
        allowedTCPPorts = [ 8901 8890 8189 ];
        allowedUDPPorts = [ 8189 ];
      };
    };
  };
}
