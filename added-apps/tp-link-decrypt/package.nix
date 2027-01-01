{ lib, stdenv, src, version, fetchurl, openssl, xxd, binutils-unwrapped, squashfsTools, ubi_reader }:

# Upstream's extract_keys.sh downloads TP-Link files over plain HTTP and digs the
# keys out of them. The same is done here with pinned hashes, and only the keys
# (a few bytes) are kept. The hashes cover the keys, not the downloads.
let
  key = { name, url, hash, nativeBuildInputs ? [ ], extract }: fetchurl {
    inherit name url hash nativeBuildInputs;
    downloadToTemp = true;
    postFetch = extract;
  };

  # Cameras: Tapo C210, public key in sbin/slpupgrade of the squashfs.
  rsa0 = key {
    name = "tp-link-rsa-0";
    url = "https://download.tplinkcloud.com/firmware/Tapo_C210v1_en_1.3.1_Build_221218_Rel.73283n_u_1679534600836.bin";
    hash = "sha256-dz0KqVSJKqbK27nLq2jtbKjV/iskLI1ntc7C2NHL1fg=";
    nativeBuildInputs = [ squashfsTools binutils-unwrapped ];
    extract = ''
      unsquashfs -no-xattrs -o 1600000 -d root "$downloadedFile" sbin/slpupgrade
      strings root/sbin/slpupgrade | grep BgIAAAwk | tr -d '\n' > "$out"
    '';
  };

  # Routers: AX6000, public key in usr/bin/nvrammanager of the UBI image.
  rsa1 = key {
    name = "tp-link-rsa-1";
    url = "https://download.tplinkcloud.com/firmware/ax6000v2-up-ver1-1-2-P1%5B20230731-rel41066%5D_1024_nosign_2023-07-31_11.26.17_1693471186048.bin.rollback";
    hash = "sha256-ZqeKpxD1L3/MksaZJvCxNqeQGJvlRT842BvtkIAuehw=";
    nativeBuildInputs = [ ubi_reader binutils-unwrapped ];
    extract = ''
      tail -c +$((0x3C1233 + 1)) "$downloadedFile" > image.ubi
      ubireader_extract_files -o root image.ubi
      strings "$(find root -type f -name nvrammanager | head -n 1)" \
        | grep BgIAAAwk | tr -d '\n' > "$out"
    '';
  };

  # Switches: DES key and IV, 8 bytes each, from TP-Link's GPL release (270 MB).
  des = key {
    name = "tp-link-des";
    url = "https://static.tp-link.com/resources/gpl/rtk-maple_gpl.tar.gz";
    hash = "sha256-nTaUf2s2/CuC4toQsi48gfJhliqu6l+Q48HzlsaSfEk=";
    nativeBuildInputs = [ xxd ];
    extract = ''
      tar -xzOf "$downloadedFile" --wildcards '*/libservice.so.0.0.0' > libservice.so
      od -An -v -tx1 -j $((0xdda70)) -N 16 libservice.so | xxd -r -p > "$out"
    '';
  };
in
stdenv.mkDerivation {
  pname = "tp-link-decrypt";
  inherit src version;

  nativeBuildInputs = [ xxd ];
  buildInputs = [ openssl ];

  # A file shorter than its header made the program write past its buffer.
  postPatch = ''
    substituteInPlace src/tp-link-decrypt.c --replace-fail \
      '//printf("fw_buffer is size %u\n", fw_size);' \
      'if (fw_size < 0x400) { fprintf(stderr, "File is too small to be firmware\n"); return 1; }'
  '';

  preBuild = ''
    mkdir -p include
    cp ${rsa0} RSA_0
    cp ${rsa1} RSA_1
    head -c 8 ${des} > DES_KEY
    tail -c 8 ${des} > DES_IV
    for name in RSA_0 RSA_1 DES_KEY DES_IV; do
      xxd -i "$name" > "include/$name.h"
    done
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 bin/tp-link-decrypt "$out/bin/tp-link-decrypt"
    runHook postInstall
  '';

  meta = {
    description = "Decrypt TP-Link router, camera and switch firmware";
    homepage = "https://github.com/robbins/tp-link-decrypt";
    license = lib.licenses.gpl3Plus;
    mainProgram = "tp-link-decrypt";
    platforms = lib.platforms.linux;
  };
}
