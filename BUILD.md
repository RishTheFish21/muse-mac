# Rebuild the Mixed GGUF

For chat, [download Mixed directly](README.md#install). The rebuild path is for reproducing the exact selection of 312 matrices and the two corrections in [the recipe](recipe/PROVENANCE.md). It uses the same launcher and standard Python library.

Work on a powered Mac. Use an existing APFS destination with at least 16 GB free beyond any sources you keep. The three full sources total 30.61 GB. The output is 10,740,459,520 bytes. Check the exact file revisions in the recipe and run the offline plan first.

```sh
./muse-mac plan
```

## Use local sources

Replace all three input paths. The ISTA input is IQ2_XS. Keep all drives connected throughout assembly. Choose a new output filename.

```sh
./muse-mac build --out "$PWD/Muse-Glimmer-1.5-30B-Mixed.gguf" \
  --ista "/path/to/Muse-Glimmer-1.5-30B-GSQ-RCO-IQ2_XS.gguf" \
  --ora25 "/path/to/Muse-Glimmer-1.5-30B-Ora-2.5bpw.gguf" \
  --unsloth "/path/to/Muse-Glimmer-1.5-30B-UD-IQ2_XXS.gguf"
./muse-mac check "$PWD/Muse-Glimmer-1.5-30B-Mixed.gguf"
```

The assembler verifies the file before installing it. The expected SHA-256 is `e30a30d00f23a8347100167f5938afc1ec1661efe65778c7929ec3f12a6cf119`. A successful local rebuild yields the same GGUF as the release.

## Optional public reads

If you omit any sources, explicitly opt into fetching their required ranges with `--fetch-public`. A fresh network-only build requests 10,766,721,248 bytes in 584 ranges, before overhead and retries. Six sample ranges have been verified remotely. A complete network-only assembly remains unverified.

```sh
./muse-mac build --out "$PWD/Muse-Glimmer-1.5-30B-Mixed.gguf" \
  --fetch-public --mib-per-sec 2
```

To pause, press Control-C once and wait for the process to exit. Leave the hidden `.muse-assembly` work directory beside the intended output. To resume, repeat the same build command with `--resume`. A direct `download` uses a different work file and resumes by repeating the download command. Both paths refuse to replace a different file.

[Source notices](NOTICE) · [Results](RESULTS.md) · [Back to setup](README.md)

## Reproduce the launcher ZIP

From a clean Git checkout, run `python3.12 -IBS tools/package.py --out ../muse-mac-preview.zip`. The script checks the tracked file list, executable permissions and `SHA256SUMS`. It prints the ZIP digest. The resulting archive includes the Swift app source and launcher, with the weights downloaded separately. Verify an extracted copy in its own directory with `shasum -a 256 -c SHA256SUMS`.
