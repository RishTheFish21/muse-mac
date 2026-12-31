# Muse Glimmer 1.5 30B Mixed for Mac

[Download the launcher](https://github.com/RishTheFish21/muse-mac/archive/refs/heads/main.zip) · [Get the GGUF](https://huggingface.co/RishTheFish/Muse-Glimmer-1.5-30B-Mixed-GGUF) · [Install](#install) · [Releases](https://github.com/RishTheFish21/muse-mac/releases)

Meta’s 55.71 GB text model fits in one 10.74 GB GGUF. With Meta’s optional draft, Mixed generated a median 6.72 tokens/s and peaked at 12.43 GiB of server memory on a 24 GB M5 MacBook Air.

[![Muse text weights dropped from 55.71 GB to 10.74 GB. Mixed retained 97.6% of the original score on a 320-question CommonsenseQA subset. On a 24 GB M5 MacBook Air with DFlash-2, median decode was 6.72 tokens per second, peak server memory was 12.43 GiB and 23 of 24 tasks were correct within five minutes.](muse-results.png)](RESULTS.md)

The 1.88 GB draft is separate. You can run Mixed on its own with [llama.cpp](https://github.com/ggml-org/llama.cpp) or use this launcher for native chat, Terminal chat and a local API. All three use the same verified text weights. Images and audio are outside this release.

> **Help test Muse on a Mac.** We especially need results on 16 GB and 24 GB machines. Every Apple silicon Mac is welcome, including attempts that stop for low memory. [Run a local test](CONTRIBUTING.md) · [Share a reviewed report](https://github.com/RishTheFish21/muse-mac/issues/new?template=mac-benchmark.md)

## What changed

For each of Muse’s 52 layers, we measured combinations of attention and feed-forward matrices against activations from [the original BF16 model](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B). We chose 312 matrices under one size limit, rebuilt the input embedding table in Q3_K and corrected 104 normalization tensors.

The recipe draws on [ISTA-DASLab GSQ-RCO](https://huggingface.co/ISTA-DASLab/Muse-Glimmer-1.5-30B-GSQ-RCO-GGUF), [Ora 2.5 bpw](https://huggingface.co/oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF) and [Unsloth UD-IQ2_XXS](https://huggingface.co/unsloth/Muse-Glimmer-1.5-30B-GGUF). The finished file includes all the required text tensors. Some tools show the GSQ-RCO name inherited from the source header.

On 320 CommonsenseQA development questions, the original scored 79.38% and Mixed scored 77.50%. WikiText-2 perplexity increased from 14.58 to 15.62. We evaluated the original in sections, so we have no comparable BF16 speed or chat RAM figures. [Test details and limitations](RESULTS.md) · [Rebuild the GGUF](BUILD.md)

## Install

Use an Apple silicon Mac with macOS 14 or newer, Python 3.11 or newer and a Muse-compatible llama-server. We used Python 3.12 and llama-server 0.9.0. The optional native app needs Apple’s Command Line Tools. If `xcode-select -p` fails, run `xcode-select --install` first.

With [Homebrew](https://brew.sh) installed, run these commands in Terminal.

```sh
brew install python@3.12 llama.cpp
git clone https://github.com/RishTheFish21/muse-mac.git
cd muse-mac
./muse-mac setup
```

If you downloaded the launcher ZIP, open Terminal in the extracted folder instead of cloning. Run `chmod +x muse-mac contribute` if your extractor dropped the execute bits.

Download Mixed once. The launcher saves it in `~/Models/Muse`, verifies its SHA-256 and can resume an interrupted download if you repeat the command.

```sh
./muse-mac download
./muse-mac chat
```

Type `/new` to clear history or `/exit` to stop. To use a GGUF you already have, skip the download and run `./muse-mac chat "/path/to/Mixed.gguf"`. A folder works too if it contains `Muse-Glimmer-1.5-30B-Mixed.gguf`.

### Native Mac app

```sh
./muse-mac app
open "Muse 30B.app"
```

Use **Choose** to select a GGUF or folder and **Load model** to begin. The app remembers the selected location. Unload clears the conversation and releases the server. The app is built and signed locally on your Mac. It uses your installed Python and llama-server. If either moves, rebuild with `./muse-mac app --out "Muse New.app"`.

Start writing while the weights are checked and loaded. Click Send when ready to queue that exact message for this session. Edit cancels the queue. The app keeps an unsubmitted draft in the window. It uses no typing predictor and makes no model request from your text before you submit it.

<details>
<summary>Use an external drive or the optional Meta DFlash-2 draft</summary>

Choose an existing mounted drive, replacing the example path. Use APFS for automatic installation. The first two commands run Mixed alone.

```sh
./muse-mac download "/Volumes/My SSD/Muse"
./muse-mac chat "/Volumes/My SSD/Muse"
```

Stop chat first. To add the [optional draft](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/blob/916bf4e6737f6e99751310a7d4c569f21da516aa/dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf), run the following commands. Already downloaded weights are checked and reused.

```sh
./muse-mac download "/Volumes/My SSD/Muse" --draft
./muse-mac chat "/Volumes/My SSD/Muse" --draft
```

In the app, use Choose draft to select the draft file or its folder. The app can also find Meta’s draft next to Mixed under its original filename. Enable DFlash-2 before loading. The draft proposes up to four tokens for the target to verify. Speed depends on how often the target accepts them. Wait for the session to stop before disconnecting a drive.

</details>

### Memory and context

| Profile | Model files on disk | Recommended available RAM at startup |
| --- | ---: | ---: |
| Mixed alone | 10.74 GB | 10.50 GiB |
| Mixed with DFlash-2 | 12.62 GB | 12.26 GiB |

Start with Mixed alone on a 16 GB Mac. Our chat numbers come from one 24 GB machine. The 12.43 GiB peak includes the draft and excludes macOS and other apps. A 16 GB result is still needed. Available RAM here means free plus file-backed memory. These recommendations allow 512 MiB above the weight bytes and do not predict peak usage.

Run `./muse-mac setup` before loading. Low available RAM triggers a warning for chat and the API. The benchmark checks headroom more strictly. The launcher keeps a separate hard process limit and stops on elevated pressure, swap growth of at least 128 MiB, serious heat, a disconnected model drive or ten continuous minutes on battery. Keep more than 11 GiB free on the Mac’s temporary volume during a session. [Details](CONTRIBUTING.md#when-a-run-stops)

The launcher uses a 16,384-token window with Q8_0 key and value caches. History, thinking and replies all share this space. Start a fresh chat as the conversation fills up. Interactive replies have a 2,048-token cap.

### Local API

Run `./muse-mac serve` instead of chat. It starts a single local server and prints the path of a temporary session file. From another Terminal in this folder, use that path.

```sh
./muse-mac ask "/path/printed/by/serve/session.json"
```

The session file contains `base_url`, `model` and `api_key` for an OpenAI-compatible chat completions client. Keep it private. The server listens on 127.0.0.1. Press Control-C in the server Terminal to stop it. No account is needed for inference.

## Verification and license

`./muse-mac check` checks the complete model without loading it for inference. `./contribute --preview` explains the optional benchmark. The launcher never uploads chats or reports. Network access is only needed to obtain the software or weights, or to visit a link you choose.

Original launcher code uses the [Apache 2.0 license](LICENSE). Review the [notices](NOTICE), [Ora attribution](NOTICE-Ora) and [Meta usage policy](USAGE_POLICY.md) before redistributing weights or patches. This is an independent project.

[Results](RESULTS.md) · [Contribute](CONTRIBUTING.md) · [ModelLab catalog](https://github.com/RishTheFish21/ModelLab) · [Qwen for Mac](https://github.com/RishTheFish21/qwen35-mac)
