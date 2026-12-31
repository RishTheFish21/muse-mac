# Muse Mixed on a 24 GB M5 MacBook Air

[Machine-readable results](RESULTS.json) · [Model file](https://huggingface.co/RishTheFish/Muse-Glimmer-1.5-30B-Mixed-GGUF) · [Test your Mac](CONTRIBUTING.md)

## How close is it to the original?

| Text model | Weight files | CommonsenseQA, 320 questions | WikiText-2 perplexity ↓ |
| --- | ---: | ---: | ---: |
| [Meta BF16](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B) | 55.71 GB | 79.38% | 14.5829 |
| Mixed | 10.74 GB | 77.50% | 15.6181 |

Mixed uses 80.72% fewer bytes. Its CommonsenseQA score is 97.6% of the original score, calculated as 248 ÷ 254. On the same questions Mixed gained seven correct answers and lost thirteen. The difference was −1.88 percentage points with a descriptive 95% paired interval of −4.69 to +0.94 points.

We scored the five option tokens without explanations on a development subset of the validation split. For perplexity, we weighted articles equally and used 96 short training passages with 96 scored positions apiece. These two subsets cannot establish how close Mixed is to the original on coding, long conversations, tool use or reasoning in general.

We evaluated the original text weights in sections. There is no comparable live BF16 speed, peak RAM or time-to-first-token measurement on this machine. GB is decimal file size. GiB is memory in multiples of 2³⁰ bytes.

## What happened in chat?

| One 24-task development session | Mixed with Meta DFlash-2 |
| --- | ---: |
| Text target plus draft on disk | 12.624 GB |
| Peak server process family | 12.434 GiB |
| Peak system swap increase | 0 MiB |
| Median decode rate | 6.72 tokens/s |
| Pooled decode rate | 6.23 tokens/s |
| Median time to complete | 40.76 seconds |
| Correct within one minute | 18 of 24 |
| Correct within five minutes | 23 of 24 |

The server was already running. We used stock llama.cpp, a 16,384-token context, Q8_0 caches, low reasoning effort, a cap of 8,192 generated tokens and up to four proposals from the separate 1.88 GB Meta draft. Decode rate excludes prompt processing. We computed the median across tasks and the pooled rate as total tokens divided by total decode time. The memory peak spans the session including fixed workloads, and excludes macOS and other applications.

The short `./contribute` probe has different prompts and a 128-token cap. Interactive chat caps each response at 2,048 tokens. Neither mode reproduces the 24-task run.

### What about another GGUF of the same size?

Against [Unsloth UD-IQ2_XXS](https://huggingface.co/unsloth/Muse-Glimmer-1.5-30B-GGUF) at 10.741 GB, Mixed reduced perplexity by 2.80% but answered three fewer questions correctly. On the same chat setup Unsloth reached a 6.48 tokens/s median, 6.30 pooled and 12.391 GiB peak. It solved 20 tasks in one minute and 23 in five. Mixed took 8.64% longer overall on the separate fixed 512-token input and 256-token output test. The difference at 4,096 input tokens was 0.04%. There was no consistent overall speed advantage.

## What remains open

Results come from one 24 GB machine. We need real 16 GB trials and longer runs on other chips. No independent final evaluation or maximum-context test is included. This preview ships the standard GGUF and uses stock llama.cpp. Experimental kernels and speculative sampling research are separate.

[Install the launcher](README.md#install) · [Reconstruct the file](BUILD.md)
