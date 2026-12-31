# Test Muse on your Mac

A failed start on a 16 GB Mac helps us as much as a successful one on a larger machine. We especially want results from 16 GB and 24 GB Macs. Every Apple silicon chip and memory size is welcome.

## Run the short test

1. Follow [Install](README.md#install) and get Mixed. Save your work, close any existing Muse session, plug in your Mac and leave other apps in a stable state.
2. From the launcher folder, preview what the test will collect. Pick a fresh filename each time.

```sh
./muse-mac setup
./contribute --preview
./contribute --out mixed-solo.json
./contribute --inspect mixed-solo.json
```

If your file is on an external drive, pass its path before the options. If you already have Meta’s draft next to Mixed and enough free memory, try a second run.

```sh
./contribute "/Volumes/My SSD/Muse" --draft --out mixed-draft.json
./contribute --inspect mixed-draft.json
```

You can also pass `--draft "/path/to/draft.gguf"`. Each run starts a fresh server, warms it up, then times three fixed prompts capped at 128 new tokens including reasoning. The cap may be reached before visible text appears. This is a compatibility and short speed check. [The 24-task chat test](RESULTS.md) used a different workload.

## What to share

Nothing uploads automatically. Read the actual JSON in a text editor first. [Open a Mac benchmark issue](https://github.com/RishTheFish21/muse-mac/issues/new?template=mac-benchmark.md) and paste only the reviewed report. Include whether you ran solo or with the draft, test order, internal storage or external SSD, and whether other apps were busy. Report both completed and stopped attempts.

The report records chip family, RAM, macOS and server versions, settings, finish status, timing and token counts, resource peaks, pressure, power and thermal information. Its schema excludes chat content, paths, serial numbers, usernames and credentials. A hardware combination may still identify you. Keep session files, raw logs, credentials, conversations, model weights and screenshots with personal details private. If no report was saved, share a redacted error, the chip, RAM, macOS and llama.cpp version if known.

## When a run stops

- **Low headroom.** Close large apps, try solo first and check `./muse-mac setup`. The test requires free plus file-backed memory at least 512 MiB above the model files, both at startup and after verification. Chat and the API warn when available memory falls short. All modes enforce a hard limit of the smaller of 16 GiB or installed RAM minus 3 GiB.
- **Pressure, swap or heat.** The launcher stops on elevated memory pressure, swap growth of at least 128 MiB since startup or serious thermal state. Let the Mac recover before retrying. A stop can reflect activity outside Muse.
- **Power or storage.** Reconnect power within ten continuous minutes. Keep more than 11 GiB free on the temporary volume. The launcher also monitors selected files for drive disconnects and changes. Stop Muse before ejecting a drive.
- **Startup.** Check that the executable supports Muse and the requested flags with `./muse-mac setup`. If the server lacks draft support, try without `--draft`. Run `./muse-mac check` on your model to verify its contents.

## Compare reports offline

```sh
./muse-mac reports mixed-solo.json mixed-draft.json
./muse-mac reports --json mixed-solo.json mixed-draft.json
```

The reader rejects unknown fields, drops duplicate records and groups by hardware, software and settings. `large` identifies Mixed. Only completed runs contribute to speed. It uses the median of each run’s three trials followed by the median across completed runs. A report count cannot establish how many people or machines participated.

## Contribute code

Run `python3.12 -IBS -m unittest discover -s tests` from the launcher folder. The tests use small fixtures and a local stand-in for the server. Run `./tests/check_app.sh` for the native message queue. This needs the Command Line Tools. Include the change, the test command and any relevant hardware details in your pull request. Keep reports and model files out of commits.
