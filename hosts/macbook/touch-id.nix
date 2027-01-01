# sudo takes a finger or the password, whichever comes first. pam_fprintd itself waits for the finger
# alone, and the password is asked for only after it gives up. Only this module is patched and only for
# sudo: the daemon stays Aurora's, and polkit's windows have no terminal to read from.
{ config, lib, ... }:

let
  fprintd = config.services.fprintd.package.overrideAttrs (old: {
    patches = old.patches ++ [ ./touch-id-or-password.patch ];
  });
in
{
  security.pam.services.sudo.rules.auth.fprintd = {
    modulePath = lib.mkForce "${fprintd}/lib/security/pam_fprintd.so";
    settings = {
      tty-password = true;
      # Seconds to type in. After that the usual password prompt follows.
      timeout = 120;
    };
  };
}
