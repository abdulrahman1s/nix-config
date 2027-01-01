{
  config,
  lib,
  pkgs,
  username,
  ...
}:

# Becoming root takes the password and a touch on a security key, so a program
# that has learned the password still cannot do it alone.
#
# Register each key with this command, and add what it prints to `keys`:
#
#   nix shell nixpkgs#pam_u2f -c pamu2fcfg -n -o pam://nixos -i pam://nixos
#
# These are public keys, not secrets. If all keys are lost, log in as root on a
# text console: `login` asks only for the password, and only root can start it.

let
  keys = [ ];

  registered = lib.concatMapStrings (key: ":" + lib.removePrefix ":" key) keys;
in
{
  assertions = [
    {
      assertion = lib.length keys != 1;
      message = "system/security-key.nix: register a second key too, or losing the only one locks you out of sudo.";
    }
  ];

  security.pam.u2f = {
    # `sufficient`, the default, would let a touch replace the password.
    control = "required";
    settings = {
      cue = true;
      origin = "pam://nixos";
      appid = "pam://nixos";
      # Not ~/.config/Yubico, where any program could add a key of its own.
      # `su` looks up the user it changes to, hence root.
      authfile = pkgs.writeText "u2f-keys" ''
        ${username}${registered}
        root${registered}
      '';
    };
  };

  # Every way to become root; run0 and Nixbox go through polkit-1.
  security.pam.services = lib.genAttrs [ "sudo" "sudo-i" "su" "su-l" "polkit-1" ] (_: {
    u2f.enable = keys != [ ];
  });
}
