# Waydroid with waydroid-nvidia (https://github.com/Shiro836/waydroid-nvidia): Android
# in a container, drawing on the NVIDIA card through the host's own kernel module.
#
# Everything comes from one release, so update `version` and all hashes together, and
# waydroidRev from packaging/ci/pins.env there. module.nix runs it and explains the
# sandbox. Only the default driver mode is packaged: `--mode venus` and `glibc-shim` stop
# with "required guest payload missing" before they change anything.
{ lib
, waydroid
, fetchFromGitHub
, fetchurl
, python3
, bash
, binutils
, bubblewrap
, coreutils
, dnsmasq
, e2fsprogs
, findutils
, gawk
, gnugrep
, gnused
, iproute2
, iptables
, kmod
, lxc
, util-linux
, zstd
}:

let
  version = "0.3.0";
  tag = "v${version}";

  waydroidRev = "a33a5c0b31d89d6ce687381104b30aff4dd2d330";

  integration = fetchFromGitHub {
    owner = "Shiro836";
    repo = "waydroid-nvidia";
    inherit tag;
    hash = "sha256-AZOTj0mIEMXZuhKj+Fxe6pev5lABi7Ns2ov+Bt6Fi2A=";
  };

  asset = name: sha256: fetchurl {
    url = "https://github.com/Shiro836/waydroid-nvidia/releases/download/${tag}/${name}";
    inherit sha256;
  };
  driver = asset "waydroid-nvidia-native-x86_64-${tag}.tar.zst" "6181d9d062493c7647d47aaa45b93c721c123a131f8337c69269e2c35a40c3f8";
  vendorImage = asset "waydroid-nvidia-vendor-x86_64-${tag}.zip" "fd02c4ad11fc4a2b46119bb9f14c9d8481d40cb7ede1ebf20397c6ddfdbfe64c";
  vendorChannel = asset "waydroid-nvidia-vendor-ota-${tag}.json" "72622d5c84e1387d7e8a11c241ae870024bdfe5a59f636b2222f5325ebf5e529";

  # What the setup and the check before every start call.
  runtimePath = [
    bash
    binutils
    bubblewrap
    coreutils
    dnsmasq
    e2fsprogs # debugfs reads the Android images
    findutils
    gawk
    gnugrep
    gnused
    iproute2
    iptables
    kmod
    lxc
    python3
    util-linux
  ];
in
# The iptables variant needs an old kernel module, which module.nix does not let the service load.
(waydroid.override { withNftables = true; }).overrideAttrs (old: {
  pname = "waydroid-nvidia";
  inherit version;

  src = fetchFromGitHub {
    owner = "waydroid";
    repo = "waydroid";
    rev = waydroidRev;
    hash = "sha256-V8TTnfnsujDnW9Q2SZN/+2jPxxtWLbiSTydK8Jv4QS0=";
  };

  patches = (old.patches or [ ]) ++ [
    "${integration}/patches/waydroid/0001-nvidia-integration.patch"
    "${integration}/waydroid/0001-lxc-nvidia-native-mounts.patch"
    ./sandbox.patch
  ];

  nativeBuildInputs = old.nativeBuildInputs ++ [ zstd ];

  # The release's Android files are checked against their recorded hashes at every start.
  dontStrip = true;
  dontPatchELF = true;
  dontPatchShebangs = true;

  postPatch = (old.postPatch or "") + ''
    cmp ${integration}/waydroid/nvidia_native.py tools/helpers/nvidia_native.py
    # It is imported, never run: the Python wrapper would replace an executable one.
    chmod a-x tools/helpers/nvidia_native.py
  '';

  postInstall = (old.postInstall or "") + ''
    # The installer goes by the names of the release, without a store hash.
    root=$TMPDIR/release
    image=$TMPDIR/waydroid-nvidia-vendor-x86_64-${tag}.zip
    channel=$TMPDIR/waydroid-nvidia-vendor-ota-${tag}.json
    ln -s ${vendorImage} $image
    ln -s ${vendorChannel} $channel
    bash ${integration}/packaging/native/install-native.sh ${integration} ${driver} $image $channel "$root" ${tag}
    rm "$root/usr/lib/waydroid-nvidia/wd-native" # sudo helper for the project's developers
    mkdir -p $out/lib $out/bin $out/lib/udev/rules.d
    cp -r "$root/usr/lib/waydroid-nvidia" $out/lib/
    chmod -R u+w $out/lib/waydroid-nvidia
    mkdir $out/lib/waydroid-nvidia/guest # the payload of the other driver modes

    aur=${integration}/packaging/aur/waydroid-nvidia-bin
    install -m755 $aur/waydroid-nvidia-setup $out/bin/waydroid-nvidia-setup
    install -m644 $aur/waydroid-nvidia-gpu.rules $out/lib/udev/rules.d/70-waydroid-nvidia-gpu.rules

    native=$out/lib/waydroid-nvidia/native
    (cd $native && patch -p1 < ${./setup.patch})

    # The systemd folder is read-only here; module.nix sets what this drop-in would.
    grep -rlZ --exclude-dir=release -e /usr/lib/waydroid -e /usr/bin/python3 -e /etc/systemd/system/waydroid-container \
      $native $out/bin/waydroid-nvidia-setup $out/lib/waydroid/tools |
      xargs -0 sed -i \
        -e "s#/usr/lib/waydroid#$out/lib/waydroid#g" \
        -e "s#/usr/bin/python3#${python3}/bin/python3#g" \
        -e "s#/etc/systemd/system/waydroid-container.service.d#/var/lib/waydroid-nvidia/systemd#g"
    # Both copies must stay equal, which the setup checks.
    cp $out/lib/waydroid/tools/helpers/nvidia_native.py $native/waydroid/nvidia_native.py
    sed -i "1s|.*|#!${python3}/bin/python3|" $native/dev/driver-mode $native/dev/source-native

    # waydroid-update.service runs this, and Android's service waits for it: it must not wait
    # for Android's service in turn. The first window starts that.
    # The images are pinned, so the options that would fetch others are refused.
    substituteInPlace $out/bin/waydroid-nvidia-setup \
      --replace-fail 'if [ "$RESTORE" = 1 ]; then' '[ "$RESTORE$SYSTEM_TYPE" = 0 ] || die "the Android images are set in added-apps/waydroid (android.nix and package.nix)"
    if [ "$RESTORE" = 1 ]; then' \
      --replace-fail "running 'waydroid init' (official LineageOS 20 images without Google apps;
       for Google apps press Ctrl+C now and run 'sudo waydroid-nvidia-setup -s GAPPS' instead)" "running 'waydroid init' (with the image of added-apps/waydroid/android.nix)" \
      --replace-fail '#!/bin/bash' '#!${bash}/bin/bash' \
      --replace-fail 'say "starting waydroid-container.service again"; systemctl start' 'say "starting waydroid-container.service again"; systemctl --no-block start' \
      --replace-fail '    say "enabling and starting waydroid-container.service"
        systemctl enable --now waydroid-container.service
    ' "" \
      --replace-fail 'export LC_ALL=C' "export LC_ALL=C PATH=$out/bin:${lib.makeBinPath runtimePath}:\$PATH"

    # module.nix states these settings itself. A release that needs others must fail here.
    ${python3}/bin/python3 -I - $native/dev/source-native <<'PY'
    import importlib.machinery, importlib.util, sys
    loader = importlib.machinery.SourceFileLoader('source_native', sys.argv[1])
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('source_native', loader))
    sys.dont_write_bytecode = True
    loader.exec_module(module)
    lines = [l for l in module.render_override(None).splitlines() if l]
    device = 'sys-subsystem-waydroid_nvidia-render.device'
    assert lines[:4] == ['[Unit]', f'Wants={device}', f'After={device}', '[Service]'], lines
    assert len(lines) == 5 and lines[4].startswith('ExecStartPre=') and lines[4].endswith('/dev/driver-mode verify-active'), lines
    PY
  '';

  postFixup = (old.postFixup or "") + ''
    (cd $out/lib/waydroid-nvidia/native && ${python3}/bin/python3 -I -c '
    import sys
    sys.dont_write_bytecode = True
    sys.path.insert(0, "packaging/native")
    import release_gate
    release_gate.verify_bundle("release")')
  '';

  passthru = (old.passthru or { }) // { inherit runtimePath; };

  meta = old.meta // {
    description = "Android in a container, accelerated on NVIDIA graphics cards";
    homepage = "https://github.com/Shiro836/waydroid-nvidia";
    license = with lib.licenses; [ gpl3Plus mit ];
    platforms = [ "x86_64-linux" ];
    sourceProvenance = with lib.sourceTypes; [ fromSource binaryNativeCode ];
  };
})
