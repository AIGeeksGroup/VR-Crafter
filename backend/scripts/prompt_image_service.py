"""Loopback-only preview bridge for a local ComfyUI SDXL checkpoint (no cloud account)."""

import base64
import json
import os
import re
import time
import uuid
from functools import lru_cache
from io import BytesIO
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from pathlib import Path
import sys
from threading import Lock

from fastapi import FastAPI
from PIL import Image
from pydantic import BaseModel, Field

app = FastAPI(title="VR-Crafter text-to-image preview")
COMFY = "http://127.0.0.1:8190"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.design import parse_description, preview as structure_preview
from app.generators import GenerationError

language_lock = Lock()


@app.get("/status")
def status():
    return dict(
        service="vr-crafter-image-preview",
        checkpoint=os.environ.get("VRCRAFTER_SDXL_CHECKPOINT"),
        translation=bool(os.environ.get("VRCRAFTER_LANGUAGE_MODEL")),
        language_model=bool(os.environ.get("VRCRAFTER_LANGUAGE_MODEL")),
    )


class Prompt(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    seed: int = 42


def call(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(
        Request(COMFY + path, data, {"Content-Type": "application/json"}), timeout=20
    ) as r:
        return r.read()


@lru_cache(maxsize=1)
def instruction_model(directory):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        directory, local_files_only=True, torch_dtype=torch.bfloat16, use_safetensors=True
    ).eval()
    return tokenizer, model


def instruction(system, text):
    import torch

    with language_lock, torch.inference_mode():
        tokenizer, model = instruction_model(os.environ["VRCRAFTER_LANGUAGE_MODEL"])
        chat = tokenizer.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": text}],
            tokenize=False,
            add_generation_prompt=True,
        )
        batch = tokenizer(chat, return_tensors="pt")
        tokens = model.generate(**batch, max_new_tokens=96, do_sample=False)
        return tokenizer.decode(
            tokens[0, batch.input_ids.shape[1] :], skip_special_tokens=True
        ).strip()


@app.post("/interpret")
def interpret(request: Prompt):
    """Only the validated intent is executable. The user still reviews the preview."""
    try:
        if not os.environ.get("VRCRAFTER_LANGUAGE_MODEL"):
            raise GenerationError("Local language model not configured.")
        if re.search(r"游动|动画|跳舞|飞起来|animat|dancing|swimming", request.text, re.I):
            raise GenerationError("Animation is outside the structural editor.")
        phrase = instruction(
            "Interpret a Chinese or English architectural edit as ONE English phrase. "
            "Only windows and open grilles are supported. If the request is not representable, answer UNSUPPORTED. "
            "Output ONLY shape + material + object + optionally 'with COLOR glass'. "
            "Shape: arched or rectangular. Frame material: walnut, oak, brass, steel. Object: window or open grille. "
            "Pane colors: amber, green, blue, smoke. Defaults rectangular, brass, blue. Never invent an object "
            "for an unrelated request. No explanation. Example: a rounded top, deep brown timber and honey glass "
            "-> arched walnut window with amber glass.",
            request.text,
        )
        spec = parse_description(phrase)
        return dict(
            status="done",
            summary="Interpretation: " + phrase,
            normalized=phrase,
            spec=spec,
            preview_png=base64.b64encode(structure_preview(spec)).decode(),
        )
    except Exception as exc:
        return dict(status="error", error=str(exc))


def conditioning(text):
    if os.environ.get("VRCRAFTER_LANGUAGE_MODEL") and re.search(r"[\u3400-\u9fff]", text):
        return instruction(
            "Translate the user's image description faithfully into concise English for an image generator. "
            "Preserve the subject, materials, colors and composition. 青花瓷 is blue and white porcelain, "
            "锦鲤 is koi fish, 荷叶 is lotus leaves. Return only the English description.",
            text,
        )
    if re.search(r"[\u3400-\u9fff]", text):
        raise GenerationError(
            "Configure the local language model for Chinese prompts, or enter English."
        )
    return text


@app.post("/preview")
def preview(request: Prompt):
    try:
        ckpt = os.environ["VRCRAFTER_SDXL_CHECKPOINT"]
        text = conditioning(request.text)
        workflow = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
            "2": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "clip": ["1", 1],
                    "text": text
                    + ", front view, flat decorative surface design, fill the whole image, detailed material",
                },
            },
            "3": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "clip": ["1", 1],
                    "text": "watermark, lettering, caption, perspective mockup, border",
                },
            },
            "4": {
                "class_type": "EmptyLatentImage",
                "inputs": {"width": 768, "height": 768, "batch_size": 1},
            },
            "5": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": request.seed,
                    "steps": 20,
                    "cfg": 6,
                    "sampler_name": "euler",
                    "scheduler": "normal",
                    "denoise": 1,
                    "model": ["1", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "latent_image": ["4", 0],
                },
            },
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "PreviewImage", "inputs": {"images": ["6", 0]}},
        }
        job = json.loads(call("/prompt", {"prompt": workflow, "client_id": uuid.uuid4().hex}))[
            "prompt_id"
        ]
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            history = json.loads(call("/history/" + job)).get(job)
            if history:
                if history.get("status", {}).get("status_str") == "error":
                    raise RuntimeError("Local image sampling failed. Check the ComfyUI log.")
                info = history.get("outputs", {}).get("7", {}).get("images", [])
                if info:
                    raw = call(
                        "/view?"
                        + urlencode({k: info[0][k] for k in ("filename", "type", "subfolder")})
                    )
                    with Image.open(BytesIO(raw)) as im:
                        buf = BytesIO()
                        im.convert("RGB").save(buf, format="PNG")
                    return dict(
                        status="done",
                        summary="SDXL relief: " + text,
                        preview_png=base64.b64encode(buf.getvalue()).decode(),
                        checkpoint=ckpt,
                        seed=request.seed,
                        conditioning_text=text,
                    )
            time.sleep(0.5)
        raise RuntimeError("Timed out waiting for the local image preview.")
    except Exception as exc:
        return dict(status="error", error=str(exc))
