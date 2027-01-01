{ lib, fetchurl }:

# Google DeepMind's EmbeddingGemma 2 (text, images, audio; Apache-2.0) as the
# GGUF files ggml-org converts for llama.cpp: the text model and the "mmproj"
# holding the vision and audio encoders. Pinned to a repository revision so an
# index never silently mixes vectors of two conversions.
let
  revision = "58faf90940886df2d62be555c8765d00dac362c5"; # 2026-10-19, from google/embeddinggemma-2@914f7f89
  file = name: hash: fetchurl {
    url = "https://huggingface.co/ggml-org/embeddinggemma-2-GGUF/resolve/${revision}/${name}";
    inherit hash;
    meta = {
      description = "EmbeddingGemma 2 multimodal embedding model weights (GGUF, Q8_0)";
      homepage = "https://huggingface.co/google/embeddinggemma-2";
      license = lib.licenses.asl20;
    };
  };
in
{
  # Part of the index fingerprint: changing it embeds every file again.
  id = "ggml-org/embeddinggemma-2-GGUF@${builtins.substring 0 8 revision} Q8_0";
  model = file "embeddinggemma-2-Q8_0.gguf" "sha256-IYisHeykt33/79YDwndqnXbZ107AGEE5KYLruECwkTU=";
  mmproj = file "mmproj-embeddinggemma-2-Q8_0.gguf" "sha256-xKilJpHs70BhhDiSi9+eaDebhU4kFm8pJZI1PbCqtk8=";
}
