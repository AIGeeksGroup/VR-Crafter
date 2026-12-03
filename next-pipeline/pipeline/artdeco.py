"""Convert edited TRELLIS surface coordinates through the ART-DECO density network."""
from math import isfinite
from pathlib import Path

from .voxel_mapping import GRID_SIZE, trellis_to_unity, unity_to_trellis


class ArtDecoRefiner:
    def __init__(self, checkpoint, threshold, device):
        import torch

        if not isfinite(threshold) or threshold <= 0:
            raise ValueError("ARTDECO_DENSITY_THRESHOLD must be positive and finite.")
        path = Path(checkpoint)
        self.checkpoint = path.name
        self.threshold = threshold
        self.device = device
        data = torch.load(path, map_location="cpu", weights_only=True)
        weights = data.get("density_network_state_dict")
        if not weights:
            weights = {
                key.removeprefix("geometry.density_network."): value
                for key, value in data.get("state_dict", {}).items()
                if key.startswith("geometry.density_network.")
            }
        # Match the official DECORGAN density branch and cleaned checkpoint names.
        # Official ART-DECO checkpoints exist in two channel widths (57MB and 139MB);
        # infer each layer's channel dimensions directly from the checkpoint weights.
        layers = {}
        for index in range(9):
            w = weights[f"conv_{index}.weight"]
            if index in (5, 7):
                before, after = int(w.shape[0]), int(w.shape[1])
                layer = torch.nn.ConvTranspose3d(before, after, 4, stride=2, padding=1)
            else:
                after, before = int(w.shape[0]), int(w.shape[1])
                dilation = 2 if index in (1, 2) else 1
                layer = torch.nn.Conv3d(before, after, 3, padding=dilation, dilation=dilation)
            layers[f"conv_{index}"] = layer
        self.layers = torch.nn.ModuleDict(layers)
        self.layers.load_state_dict(weights, strict=True)
        self.layers.to(device).eval()

    def to(self, device):
        self.layers.to(device)
        self.device = device
        return self

    def refine(self, coords, *, surface_only=True):
        import torch
        from torch.nn import functional as F

        # TRELLIS indices are XYZ in Z-up world space. ART-DECO samples its
        # volume using torch.grid_sample, whose storage order is ZYX.
        x, y, z = zip(*unity_to_trellis(coords))
        coarse = torch.zeros((1, 1, 32, 32, 32), dtype=torch.float32, device=self.device)
        coarse[0, 0, [v // 2 for v in z], [v // 2 for v in y], [v // 2 for v in x]] = 1
        with torch.inference_mode():
            density = coarse
            for i, layer in enumerate(self.layers.values()):
                density = layer(density)
                if i < 8:
                    density = F.leaky_relu(density, negative_slope=0.02, inplace=True)
            if density.shape[-3:] != (128, 128, 128) or not torch.isfinite(density).all():
                raise RuntimeError("Invalid ART-DECO density output.")
            # Paper-style one-cell support dilation. Pool the fine density to
            # the native TRELLIS grid, then keep the exposed occupied surface.
            support = F.max_pool3d(coarse, 3, stride=1, padding=1)
            density = F.softplus(density) * F.interpolate(support, scale_factor=4, mode="nearest")
            occ = F.max_pool3d(density, 2)[0, 0] >= self.threshold
            if not surface_only:
                return sorted(trellis_to_unity(torch.nonzero(occ)[:, [2, 1, 0]].cpu().tolist(), GRID_SIZE))
            pad = F.pad(occ, (1, 1, 1, 1, 1, 1))
            inner = (pad[:-2, 1:-1, 1:-1] & pad[2:, 1:-1, 1:-1]
                     & pad[1:-1, :-2, 1:-1] & pad[1:-1, 2:, 1:-1]
                     & pad[1:-1, 1:-1, :-2] & pad[1:-1, 1:-1, 2:])
            surface = torch.nonzero(occ & ~inner)[:, [2, 1, 0]].cpu().tolist()
        if not surface:
            raise RuntimeError("ART-DECO produced no surface at the configured density threshold.")
        return sorted(trellis_to_unity(surface, GRID_SIZE))

