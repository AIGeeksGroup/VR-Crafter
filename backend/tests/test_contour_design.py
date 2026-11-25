import base64
import numpy as np
import pytest
from PIL import Image

from app.contour import axes, selection
from app.design import image_bytes, parse_description, preview, read_preview
from app.generators import GenerationError
from app.roof_patch import RoofMesh
from app.volume_patch import rebuild_volume
from test_volume_geometry import panel


@pytest.mark.parametrize("direction", [-3, -2, -1, 1, 2, 3])
def test_concavity_depth_and_restored_mask(direction):
    u, v, a = axes(direction)
    voxels = []
    # A sloped front, a second layer and a separate back surface.
    for x in range(8):
        for y in range(8):
            for depth in (0, 1, 5):
                p = [0, 0, 0]
                p[u], p[v], p[a] = x, y, 30 + x + (1 if direction < 0 else -1) * depth
                voxels.append(dict(zip("xyz", p), id=len(voxels)))
    path = [1, 1, 6, 1, 6, 6, 4, 6, 4, 3, 1, 3]
    selected, columns, bounds = selection(voxels, path, direction, 2, 0)
    assert len(selected) == 2 * len(columns)
    for item in selected:
        cell = [item[k] for k in "xyz"]
        assert not (cell[u] < 4 and cell[v] > 3)
        assert abs(cell[a] - (30 + cell[u])) <= 1
    assert all(lo <= hi for lo, hi in zip(bounds[:3], bounds[3:]))
    points = list(zip(path[::2], path[1::2]))
    reversed_path = [value for point in reversed(points) for value in point]
    backwards, _, _ = selection(voxels, reversed_path, direction, 2, 0)
    assert {k["id"] for k in selected} == {k["id"] for k in backwards}


@pytest.mark.parametrize(
    "text",
    [
        "turn this into a dancing dolphin",
        "不要胡桃木窗",
        "make a round steel spaceship",
        "red and green square walnut window",
        "make a walnut and oak window",
    ],
)
def test_unknown_or_conflicting_brief(text):
    with pytest.raises(GenerationError):
        parse_description(text)


def test_bilingual_structure_changes_real_geometry_and_material(tmp_path):
    a = parse_description("换成拱形胡桃木窗，配琥珀色玻璃")
    assert a == parse_description("make an arched walnut window with amber glass")
    assert a["shape"] == "arched" and a["material"] == "walnut" and a["tint"] == "amber"
    assert preview(a) != preview(dict(a, shape="rectangular"))
    src = tmp_path / "src.glb"
    panel(src, 14)
    controls = [dict(id=x * 32 + z, x=x, y=14, z=z) for x in range(8, 21) for z in range(8, 21)]
    picked, columns, bounds = selection(
        controls, [9, 9, 19, 9, 19, 19, 14, 19, 14, 15, 9, 15], 2, 4, 1
    )
    base = RoofMesh(src)
    mask = base.contour_faces(columns, 2)
    assert mask.sum() < base.box_faces(bounds).sum()
    for shape in ("arched", "rectangular"):
        dest = tmp_path / f"{shape}.glb"
        cells = rebuild_volume(
            RoofMesh(src),
            bounds,
            2,
            "described",
            dest,
            columns=columns,
            design=dict(a, shape=shape),
        )
        new = RoofMesh(dest)
        assert any("walnut wood" in m.get("name", "") for m in new.doc["materials"])
        assert any("amber" in m.get("name", "") for m in new.doc["materials"])
        np.testing.assert_array_equal(
            new.indices[(new.indices < len(base.position)).all(1)], base.indices[~mask]
        )
        assert all(
            any((x, z) == (u, v) and lo <= y <= hi for u, v, lo, hi in columns) for x, y, z in cells
        )
    assert len(RoofMesh(tmp_path / "arched.glb").indices) != len(
        RoofMesh(tmp_path / "rectangular.glb").indices
    )
    png = image_bytes(Image.new("RGB", (64, 64), (90, 150, 210)))
    bitmap = read_preview(base64.b64encode(png).decode())
    dest = tmp_path / "relief.glb"
    rebuild_volume(RoofMesh(src), bounds, 2, "image_relief", dest, columns=columns, image=bitmap)
    assert RoofMesh(dest).doc["materials"][-1]["name"] == "Prompt image relief"
    with pytest.raises(GenerationError):
        read_preview("INVALID")
