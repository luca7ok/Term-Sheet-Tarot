# Serve the models

`docker-compose.yml` runs the model servers on the RTX 5090 machine. The app runs on another machine and reaches them through an SSH tunnel.

| Service | Model | Port on the 5090 machine | Starts |
| --- | --- | --- | --- |
| `llm` | `Qwen/Qwen3.5-4B`, with LoRA A and B when set | 8000 | Always |
| `policy` | `mistralai/Shieldstral-1.0-3B` | 8001 | Always, after `llm` is ready |
| `ocr` | PaddleOCR-VL-1.6 with its layout model | 8080 | Only when asked |

Every port is open on `127.0.0.1` only, because uploaded text passes through these servers. Do not change that.

## Before the first start

- Install Docker Engine 28.0.0 or newer with Compose, and the NVIDIA Container Toolkit. With an older engine, other machines on the same network segment can reach ports that are published on `127.0.0.1` ([Docker documentation](https://docs.docker.com/engine/network/port-publishing/)), and these servers have no login.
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

If the machine has more than one GPU, choose one by writing `TAROT_GPU=1` in `serving/.env`. Compose reads that file.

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
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8000:localhost:8000 \
  -L 127.0.0.1:8001:localhost:8001 \
  -L 127.0.0.1:8080:localhost:8080 \
  <user>@<5090-machine>
```

If another program already uses one of these ports, `ssh` stops with an error. Free the port or choose another one before you start the app. Otherwise the app sends document text to that program.

Keep both the option and the `127.0.0.1` in front of each port. Without the address, `ssh` also listens on `::1` and stays up when only `127.0.0.1` is taken.

With this tunnel, the default URLs of the app work and you do not have to set them. They use `localhost`. If that name means `::1` first on your machine, set the URLs with `127.0.0.1` instead.

Label Studio in the main `docker-compose.yml` also uses port 8080. If it runs on the same machine as the app, use `-L 127.0.0.1:8118:localhost:8080` for OCR and export `TAROT_OCR_URL="http://localhost:8118"`.

### Change a setting of the app

The app reads its settings from the environment. It does not read a `.env` file, so a value that is only written there has no effect. Export a setting in the shell that starts the app:

```bash
export TAROT_LLM_MODEL="lora-a"
```

To use a copy of `.env.example`, load it in that shell first:

```bash
set -a; . ./.env; set +a
```

## Add an adapter

Set the full path of the adapter folder, the one that holds `adapter_config.json`, in `serving/.env`, which Compose reads. Then run `docker compose up -d --wait` again.

```bash
TAROT_LORA_A="/path/to/lora-a"
TAROT_LORA_B="/path/to/lora-b"
```

Either one works without the other. With neither, the server runs the untuned model.

- The adapters are served as `lora-a` and `lora-b`. The untuned model stays available under its own name.
- To make the app use LoRA A, export `TAROT_LLM_MODEL="lora-a"` in the shell that starts the app.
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

- Images are pinned by digest, and the two vLLM models by revision. The OCR models are not pinned, because PaddleX has no setting for the revision of the models it downloads. A fresh `paddlex-cache` volume gets the version that is published that day. The [ticket](../docs/tickets/W2-19-serving.md) records this exception.
- Qwen3.5 writes out its thinking by default. The server turns that off, because the app expects plain JSON.

## Embeddings on the app machine

Embeddings run on the GPU of the app machine. To run them on the CPU, set both of these on the line that starts the MCP server:

```bash
TAROT_EMBED_ALLOW_CPU=1 CUDA_VISIBLE_DEVICES="" python -m tarot.mcp_server
```

`TAROT_EMBED_ALLOW_CPU=1` alone only allows the CPU when no GPU is found. The CPU is about 30 times slower. The value must be `0` or `1`. With any other value the server does not start.
