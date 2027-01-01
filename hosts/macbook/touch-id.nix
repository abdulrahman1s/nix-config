# sudo takes a finger or the password, whichever comes first. pam_fprintd itself waits for the finger
# alone, and the password is asked for only after it gives up. Only this module is patched and only for
# sudo: the daemon stays Aurora's, and polkit's windows have no terminal to read from.
{ config, lib, pkgs, ... }:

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

  # The lock screen of linux-island reads fingers itself. After too many wrong ones Touch ID waits for a
  # password, and Aurora's module says that one was right. These are the rules that Aurora gives to
  # login, which noctalia's lock screen used (its modules/sep.nix).
  security.pam.services.linux-island.rules.auth =
    let
      inherit (config.security.pam.services.linux-island.rules.auth) unix;
    in
    {
      unix.control = lib.mkForce "[success=ok new_authtok_reqd=ok default=2]";
      aurora-touchid-rearm = {
        order = unix.order + 1;
        control = "optional";
        modulePath = "${pkgs.aurora-touchid-rearm}/lib/security/pam_aurora_touchid.so";
      };
      aurora-touchid-rearm-done = {
        order = unix.order + 2;
        control = "sufficient";
        modulePath = "${pkgs.pam}/lib/security/pam_permit.so";
      };
    };
}
