# Serve the models

`docker-compose.yml` runs the model servers on the RTX 5090 machine. The app runs on another machine and reaches them through an SSH tunnel.

| Service | Model | Port on the 5090 machine | Starts |
| --- | --- | --- | --- |
| `llm` | `Qwen/Qwen3.5-4B`, with LoRA A and B when set | 8000 | Always |
| `policy` | `mistralai/Shieldstral-1.0-3B` | 8001 | Always, after `llm` is ready |
| `ocr` | PaddleOCR-VL-1.6 with its layout model | 8080 | Only when asked |

Every port is open on `127.0.0.1` only, because uploaded text passes through these servers. Do not change that.

## Before the first start

- Install Docker with Compose and the NVIDIA Container Toolkit.
- Use an NVIDIA driver that supports CUDA 13.2, which the vLLM image is built with.
- Keep about 60 GB of disk free for the images and models. This is an estimate.

## Start and stop

Run these in the `serving` folder:

```bash
docker compose up -d --wait
docker compose --profile ocr up -d --wait ocr
docker compose --profile ocr stop ocr
docker compose --profile ocr down
```

The first line starts the language and policy models. The second and third start and stop OCR. The last one stops everything and keeps the downloaded models.

The first start downloads the models, so it can take a long time. Follow it with `docker compose logs -f`.

If the machine has more than one GPU, choose one with `TAROT_GPU=1`.

## Check

```bash
curl -s http://localhost:8000/v1/models
curl -s http://localhost:8001/v1/models
curl -s http://localhost:8080/health
```

The first two list the model names that the app has to send.

## Connect the app

On the machine that runs the app:

```bash
ssh -N -L 8000:localhost:8000 -L 8001:localhost:8001 -L 8080:localhost:8080 <user>@<5090-machine>
```

With this tunnel, the URLs in `.env.example` work as they are.

Label Studio in the main `docker-compose.yml` also uses port 8080. If it runs on the same machine as the app, use `-L 8118:localhost:8080` for OCR and set `TAROT_OCR_URL="http://localhost:8118"`.

## Add an adapter

Set the full path of the adapter folder, the one that holds `adapter_config.json`, in `serving/.env`. Then run `docker compose up -d --wait` again.

```bash
TAROT_LORA_A="/path/to/lora-a"
TAROT_LORA_B="/path/to/lora-b"
```

Either one works without the other. With neither, the server runs the untuned model.

- The adapters are served as `lora-a` and `lora-b`. The untuned model stays available under its own name.
- To make the app use LoRA A, set `TAROT_LLM_MODEL="lora-a"` where the app runs.
- The LoRA rank can be at most 32. For a higher rank, change `--max-lora-rank`.

## Memory use

The RTX 5090 has about 31.8 GiB. At least 3 GB must stay free while OCR runs.

| Part | Planned | Why |
| --- | --- | --- |
| `llm` | 0.36, about 11.5 GiB | 7.8 GiB of weights without the vision part, and about 1 GiB for 32768 tokens of context |
| `policy` | 0.27, about 8.6 GiB | 6.4 GiB of weights without the vision part, and about 1.2 GiB for 12288 tokens of context |
| `ocr` | about 8 GiB | Measured on an RTX 3060, not on the 5090 |
| Free | about 3.8 GiB | |

**Not checked on the 5090 yet.** No such GPU was available when this was written, so the images were not started and these numbers are a plan. The first person to start it should run this once with OCR stopped, and once while OCR reads a page, and write the results here:

```bash
nvidia-smi --query-gpu=memory.used,memory.free --format=csv
```

| State | Used | Free | Date |
| --- | --- | --- | --- |
| `llm` and `policy` | not checked | not checked | |
| All three, OCR reading a page | not checked | not checked | |

If less than 3 GB is free, lower `--gpu-memory-utilization` for `llm` first. vLLM refuses to start when the value is too low for the model.

## Good to know

- Images are pinned by digest, and the two vLLM models by revision. PaddleX has no setting for the revision of the models it downloads.
- Qwen3.5 writes out its thinking by default. The server turns that off, because the app expects plain JSON.

## Embeddings on the app machine

Embeddings run on the GPU of the app machine. To run them on the CPU, start the MCP server with both of these set:

```bash
TAROT_EMBED_ALLOW_CPU=1 CUDA_VISIBLE_DEVICES=""
```

`TAROT_EMBED_ALLOW_CPU=1` alone only allows the CPU when no GPU is found. It is about 30 times slower.
