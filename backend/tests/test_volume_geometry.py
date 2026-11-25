import json
import struct

import numpy as np
import pytest

from app.roof_patch import RoofMesh
from app.volume_patch import rebuild_volume


def panel(path, height):
    grid = np.array([(x, height, z) for z in range(8, 21) for x in range(8, 21)])
    pos = ((grid - 31.5) / [-64, 64, 64]).astype("<f4")
    faces = []
    for z in range(12):
        for x in range(12):
            i = z * 13 + x
            faces.extend([i, i + 1, i + 13, i + 1, i + 14, i + 13])
    doc = dict(
        asset={"version": "2.0"},
        scenes=[{"nodes": [0]}],
        nodes=[{"mesh": 0}],
        meshes=[
            {
                "primitives": [
                    {
                        "indices": 3,
                        "material": 0,
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                    }
                ]
            }
        ],
        materials=[{"pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.5, 0.4, 1]}}],
        bufferViews=[],
        accessors=[],
    )
    binary = bytearray()
    arrays = [
        pos,
        np.tile([0, 1, 0], (len(pos), 1)).astype("<f4"),
        (grid[:, [0, 2]] / 32).astype("<f4"),
        np.asarray(faces, dtype="<u4"),
    ]
    for i, (data, kind) in enumerate(zip(arrays, ["VEC3", "VEC3", "VEC2", "SCALAR"])):
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(binary), byteLength=data.nbytes))
        doc["accessors"].append(
            dict(bufferView=i, componentType=5125 if i == 3 else 5126, type=kind, count=len(data))
        )
        binary.extend(data.tobytes())
    doc["buffers"] = [{"byteLength": len(binary)}]
    header = json.dumps(doc).encode()
    header += b" " * (-len(header) % 4)
    path.write_bytes(
        struct.pack("<4sIIII", b"glTF", 2, 28 + len(header) + len(binary), len(header), 0x4E4F534A)
        + header
        + struct.pack("<II", len(binary), 0x004E4942)
        + binary
    )


@pytest.mark.parametrize("style", ["inset", "outset", "frame", "grille", "sample"])
def test_volumetric_insert_can_be_edited_again(tmp_path, style):
    source, candidate, result, cut = [
        tmp_path / (s + ".glb") for s in ("base", "candidate", "result", "cut")
    ]
    panel(source, 14)
    panel(candidate, 14.3)
    bounds = [10, 11, 10, 18, 17, 18]
    mesh = RoofMesh(source)
    outside = mesh.indices[~mesh.box_faces(bounds)].copy()
    cells = rebuild_volume(
        mesh, bounds, 2, style, result, RoofMesh(candidate) if style == "sample" else None
    )
    new = RoofMesh(result)
    assert cells and np.all((np.array(cells) >= bounds[:3]) & (np.array(cells) <= bounds[3:]))
    np.testing.assert_array_equal(new.indices[(new.indices < len(mesh.position)).all(1)], outside)
    np.testing.assert_array_equal(new.position[: len(mesh.position)], mesh.position)
    if style in ("inset", "outset"):
        assert set(new.material_ids) == set(mesh.material_ids)
    else:
        assert len(set(new.material_ids)) >= 2
    assert len(new.indices) != len(mesh.indices)
    new.cut([], cut, bounds)
    np.testing.assert_array_equal(RoofMesh(cut).indices, outside)
