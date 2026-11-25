"""Run the desktop volume study against a configured TRELLIS.2 backend.

Example: python scripts/run_volume_study.py --server http://localhost:8004 --out ../study
Each baseline is submitted once per fresh output folder. Reuse the same folder to
retry a failed export or resume a committed box operation. GPU requests run serially.
"""

import argparse
import json
import time
from pathlib import Path

import httpx
from PIL import Image

from measure_volume import RoofMesh, box_at, compare
from app.volume_patch import rebuild_volume

BACKEND = Path(__file__).resolve().parents[1]
CASES = {
    "house": ("reference_house", 42, [(-3, (25, 24)), (2, (32, 30))]),
    "backpack": ("5a6c81d3", 42, [(3, (30, 38)), (1, (32, 29))]),
    "bottle": ("74fe541e", 42, [(3, (32, 28)), (1, (32, 44))]),
    "helmet": ("290af2dd", 7, [(3, (32, 32)), (1, (32, 39))]),
    "house43": ("reference_house", 43, [(-3, (25, 24)), (2, (32, 30))]),
    "backpack43": ("5a6c81d3", 43, [(3, (30, 38)), (1, (32, 29))]),
}


def checked(response):
    response.raise_for_status()
    r = response.json()
    if r.get("status") != "done":
        raise RuntimeError(r.get("error", "Empty server response"))
    return r


def save_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(path)


def asset(client, server, out, name, online):
    prefix, seed, sites = CASES[name]
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    baseline = folder / "base.json"
    if not baseline.exists():
        image = (
            BACKEND / "examples/reference_house.png"
            if prefix == "reference_house"
            else next(
                (BACKEND / "third_party/TRELLIS.2/assets/example_image").glob(prefix + "*.webp")
            )
        )
        t = time.perf_counter()
        with image.open("rb") as f:
            response = checked(
                client.post(
                    server + "/generate",
                    files={"file": (image.name, f)},
                    data=dict(seed=str(seed), max_voxels="65536", response_mode="both"),
                )
            )
        save_json(baseline, response)
        save_json(folder / "generate-time.json", {"seconds": time.perf_counter() - t})
    r = json.loads(baseline.read_bytes())
    path = folder / "base.glb"
    if not path.exists():
        result = client.get(r["model_url"])
        result.raise_for_status()
        path.write_bytes(result.content)
    base = RoofMesh(path)
    for site, (direction, anchor) in enumerate(sites):
        bounds = box_at(base, direction, anchor, 8, 8, 9)
        removed = [
            v["id"]
            for v in r["voxels"]
            if all(bounds[i] <= v[k] <= bounds[i + 3] for i, k in enumerate("xyz"))
        ]
        styles = ["inset", "outset", "frame", "grille"]
        if site == 0 and online and not name.endswith("43"):
            styles.append("sample")
        for style in styles:
            dest = folder / f"{site}-{style}"
            dest.mkdir(exist_ok=True)
            if (dest / "result.json").exists():
                continue
            output = dest / "edited.glb"
            t = time.perf_counter()
            if style == "sample":
                current = checked(client.get(r["generation_url"]))
                already_committed = current["revision"] == 2

                def post(op, selected):
                    body = dict(
                        operation=op,
                        style=style,
                        base_revision=current["revision"],
                        max_voxels=65536,
                        voxels=current["voxels"],
                        bounds=bounds,
                        direction=direction,
                        selected_ids=selected,
                        center_x=anchor[0],
                        center_z=anchor[1],
                    )
                    return checked(client.post(r["patch_url"], json=body))

                if current["revision"] == 0:
                    current = post("delete", removed)
                if current["revision"] == 1:
                    if current.get("patch_bounds") != bounds:
                        raise ValueError("Different pending region")
                    current = post("regenerate", [])
                    save_json(dest / "response.json", current)
                if current["revision"] != 2:
                    raise ValueError("Use an unmodified study generation")
                elapsed = None if already_committed else time.perf_counter() - t
                result = client.get(current["model_url"])
                result.raise_for_status()
                output.write_bytes(result.content)
            else:
                rebuild_volume(RoofMesh(path), bounds, direction, style, output)
                elapsed = time.perf_counter() - t
            stats, before, after = compare(base, RoofMesh(output), bounds, direction)
            stats.update(
                model=name,
                seed=seed,
                site=site,
                bounds=bounds,
                direction=direction,
                style=style,
                seconds=elapsed,
            )
            save_json(dest / "result.json", stats)
            Image.fromarray(after[::-1]).save(dest / "view.png")
            print(name, site, style, stats["median_shift"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--models", nargs="+", choices=list(CASES), default=list(CASES))
    p.add_argument("--skip-ai", action="store_true")
    a = p.parse_args()
    with httpx.Client(timeout=1200) as client:
        for name in a.models:
            asset(client, a.server.rstrip("/"), a.out, name, not a.skip_ai)
