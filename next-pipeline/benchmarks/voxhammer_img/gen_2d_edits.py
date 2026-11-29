"""Generate seed-labelled roof edits with SDXL inpainting."""
import argparse
import math
import os
from pathlib import Path
from time import perf_counter

MODEL = "diffusers/stable-diffusion-xl-1.0-inpainting-0.1"


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src-image", type=Path, required=True)
    p.add_argument("--mask-image", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--model", default=MODEL, help="Local SDXL directory or Hugging Face repo ID")
    p.add_argument("--gpu", metavar="DEVICE", help="Override CUDA_VISIBLE_DEVICES")
    p.add_argument("--offline", action="store_true", help="Use local or cached model weights")
    p.add_argument("--prompt", default="A Japanese house with a taller raised tiled roof, "
                                      "layered dark ceramic tiles, deep eaves, the same studio view.")
    p.add_argument("--negative-prompt", default="floating tiles, distorted walls, extra buildings, text")
    p.add_argument("--seeds", nargs="+", type=int, default=[42, 123, 777, 2025])
    p.add_argument("--strength", type=float, default=0.95)
    p.add_argument("--guidance", type=float, default=8.5)
    p.add_argument("--steps", type=int, default=35)
    p.add_argument("--blur-mask", type=float, default=4, help="Feather radius in pixels")
    p.add_argument("--dilate-mask", type=int, default=0,
                   help="Expand the model's conditioning mask in pixels. Export stays inside original mask.")
    args = p.parse_args()
    if not 0 < args.strength <= 1 or int(args.steps * args.strength) < 1:
        p.error("strength must be in (0, 1] and yield at least one denoising step")
    if args.blur_mask < 0 or args.dilate_mask < 0:
        p.error("mask radii must be nonnegative")
    return args


def edit_masks(mask, dilation, blur):
    from PIL import ImageChops, ImageFilter

    hard = mask.point(lambda x: 255 if x else 0)
    if not hard.getbbox():
        raise ValueError("Edit mask is empty")
    conditioning = hard.filter(ImageFilter.MaxFilter(2 * dilation + 1)) if dilation else hard
    soft = conditioning.filter(ImageFilter.GaussianBlur(blur)) if blur else conditioning
    return soft, ImageChops.multiply(soft, hard)


def main():
    args = arguments()
    os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    if args.gpu is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = args.gpu

    from PIL import Image, ImageDraw, ImageOps
    import torch
    from diffusers import StableDiffusionXLInpaintPipeline

    if not torch.cuda.is_available():
        raise RuntimeError("No CUDA device is visible to SDXL")

    with Image.open(args.src_image) as image:
        src = image.convert("RGB")
    with Image.open(args.mask_image) as image:
        mask = image.convert("L")
    if src.size != mask.size or any(n % 8 for n in src.size):
        raise ValueError("Use matching source/mask dimensions divisible by eight")
    conditioning, alpha = edit_masks(mask, args.dilate_mask, args.blur_mask)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    pipe = StableDiffusionXLInpaintPipeline.from_pretrained(
        args.model, local_files_only=args.offline, torch_dtype=torch.float16,
    ).to("cuda")
    cols = math.ceil(math.sqrt(len(args.seeds)))
    rows = math.ceil(len(args.seeds) / cols)
    grid = Image.new("RGB", (cols * 384, rows * 412), "white")
    draw = ImageDraw.Draw(grid)
    start = perf_counter()
    with torch.inference_mode():
        for i, seed in enumerate(args.seeds):
            generated = pipe(prompt=args.prompt, negative_prompt=args.negative_prompt,
                             image=src, mask_image=conditioning, width=src.width, height=src.height,
                             strength=args.strength, guidance_scale=args.guidance,
                             num_inference_steps=args.steps,
                             generator=torch.Generator(device="cuda").manual_seed(seed)).images[0]
            edited = Image.composite(generated.convert("RGB"), src, alpha)
            edited.save(args.out_dir / f"2d_edit_seed{seed}.png")
            tile = ImageOps.contain(edited, (384, 384), Image.Resampling.LANCZOS)
            x, y = i % cols * 384, i // cols * 412
            grid.paste(tile, (x + (384 - tile.width) // 2, y + (384 - tile.height) // 2))
            draw.text((x + 8, y + 390), f"Seed {seed}", fill="black")
    grid.save(args.out_dir / "2d_edit_grid.png")
    print(f"Generated {len(args.seeds)} edits in {perf_counter() - start:.1f}s", flush=True)


if __name__ == "__main__":
    main()
