"""Local edits to the single static, indexed triangle mesh exported by TRELLIS.2."""
import json
import struct
from pathlib import Path

from .generators import GenerationError


class RoofMesh:
    def __init__(self, path):
        import numpy as np

        data = Path(path).read_bytes()
        magic, version, total, size, tag = struct.unpack_from("<4s4I", data)
        if (magic, version, total, tag) != (b"glTF", 2, len(data), 0x4E4F534A):
            raise GenerationError("Invalid binary glTF.")
        self.doc = json.loads(data[20:20+size])
        self.binary = bytearray(data[28+size:])
        node, = self.doc["nodes"]
        if node.get("mesh") != 0 or any(k in node for k in ("matrix","rotation","translation","scale","skin")):
            raise GenerationError("Roof edits require the aligned static TRELLIS mesh.")
        mesh, = self.doc["meshes"]
        primitives = mesh["primitives"]
        self.primitive = primitives[0]
        if any(p.get("mode",4) != 4 or "targets" in p or p["attributes"] != self.primitive["attributes"] for p in primitives):
            raise GenerationError("Roof edits require indexed triangles.")
        self.position = self.array(self.primitive["attributes"]["POSITION"], "VEC3", {5126:"<f4"}, 3)
        groups = [self.array(p["indices"], "SCALAR", {5123:"<u2",5125:"<u4"}, 1).reshape(-1,3) for p in primitives]
        self.indices = np.concatenate(groups)
        self.material_ids = np.concatenate([np.full(len(f),p.get("material",-1),int) for p,f in zip(primitives,groups)])
        self.grid = self.position.astype(float) * np.array([-64,64,64]) + 31.5

    def array(self, index, shape, types, width):
        import numpy as np

        a = self.doc["accessors"][index]
        view = self.doc["bufferViews"][a["bufferView"]]
        if a["type"] != shape or a["componentType"] not in types or view["buffer"] != 0 or "byteStride" in view or "sparse" in a:
            raise GenerationError("Unsupported TRELLIS mesh accessor layout.")
        offset = view.get("byteOffset",0) + a.get("byteOffset",0)
        return np.frombuffer(self.binary, types[a["componentType"]], a["count"]*width, offset).reshape(-1,width).copy()

    def replace(self, index, values):
        a = self.doc["accessors"][index]
        # Append a private view so shared source views and all material images survive unchanged.
        self.binary.extend(bytes(-len(self.binary) % 4))
        view = dict(buffer=0, byteOffset=len(self.binary), byteLength=values.nbytes)
        self.binary.extend(values.tobytes())
        a.update(bufferView=len(self.doc["bufferViews"]), byteOffset=0, count=len(values),
                 min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        self.doc["bufferViews"].append(view)

    def write(self, path):
        self.doc["buffers"][0]["byteLength"] = len(self.binary)
        self.binary.extend(bytes(-len(self.binary) % 4))
        header = json.dumps(self.doc,separators=(",",":")).encode()
        header += b" " * (-len(header) % 4)
        with Path(path).open("wb") as f:
            f.write(struct.pack("<4s4I",b"glTF",2,28+len(header)+len(self.binary),len(header),0x4E4F534A))
            f.write(header)
            f.write(struct.pack("<II",len(self.binary),0x004E4942))
            f.write(self.binary)

    def patch_faces(self, removed):
        import numpy as np

        # A face is removable only when its entire bounding box lies in the 3-D
        # union of deleted cells. Crossing triangles stay with the original rim.
        mask = np.zeros((64,64,64), dtype=np.int32)
        for v in removed:
            mask[v["x"],v["y"],v["z"]] = 1
        return self._contained(mask)

    def contour_faces(self, columns, direction):
        import numpy as np
        from .contour import axes
        u,v,a=axes(direction)
        mask=np.zeros((64,64,64),dtype=np.int32)
        for x,y,lo,hi in columns:
            key=[0]*3
            key[u],key[v],key[a]=x,y,slice(lo,hi+1)
            mask[tuple(key)]=1
        return self._contained(mask)

    def _contained(self, mask):
        import numpy as np
        sums = np.pad(mask, ((1,0),)*3).cumsum(0).cumsum(1).cumsum(2)
        cells = np.floor(self.grid+.5).astype(int)[self.indices]
        lower, upper = cells.min(1), cells.max(1)+1
        valid = (lower>=0).all(1) & (upper<=64).all(1)
        x,y,z = lower.clip(0,64).T
        X,Y,Z = upper.clip(0,64).T
        count = (sums[X,Y,Z]-sums[x,Y,Z]-sums[X,y,Z]-sums[X,Y,z]
                 +sums[x,y,Z]+sums[x,Y,z]+sums[X,y,z]-sums[x,y,z])
        inside = valid & (count == (upper-lower).prod(1))
        if not inside.any() or inside.all():
            raise GenerationError("The selection has no removable roof surface or covers the entire mesh.")
        return inside

    def face_groups(self, indices, materials):
        import numpy as np

        groups = []
        for material in np.unique(materials):
            a = len(self.doc["accessors"])
            self.doc["accessors"].append(dict(componentType=5125,type="SCALAR"))
            self.replace(a, indices[materials==material].astype("<u4").reshape(-1,1))
            p = dict(indices=a, attributes=self.primitive["attributes"], mode=4)
            if material >= 0:
                p["material"] = int(material)
            groups.append(p)
        self.doc["meshes"][0]["primitives"] = groups

    def box_faces(self, bounds):
        import numpy as np

        xyz = self.grid[self.indices]
        # Keep crossing triangles as the seam; never cut through exterior faces.
        mask = ((xyz >= np.array(bounds[:3])-.5) & (xyz <= np.array(bounds[3:])+.5)).all(axis=(1,2))
        if not mask.any() or mask.all():
            raise GenerationError("Select a box containing part of the visible mesh.")
        return mask

    def cut(self, removed, destination, bounds=None, columns=None, direction=2):
        faces = self.contour_faces(columns,direction) if columns else self.box_faces(bounds) if bounds else self.patch_faces(removed)
        self.face_groups(self.indices[~faces], self.material_ids[~faces])
        self.write(destination)

    def refill(self, removed, candidate, destination):
        import numpy as np
        from scipy.spatial import cKDTree

        inside = self.patch_faces(removed)
        # Weld by exact position for boundary classification, including UV seam duplicates.
        xyz, inverse = np.unique(self.grid, axis=0, return_inverse=True)
        inverse = inverse.ravel()
        original = inverse[self.indices]
        interior = np.unique(original[inside])
        fixed = np.unique(original[~inside])
        movable = np.setdiff1d(interior, fixed)
        if not len(movable):
            raise GenerationError("The selected surface has no interior to regenerate.")
        points = xyz[movable]
        reference = RoofMesh(candidate).grid
        distance, near = cKDTree(reference).query(points,k=8)
        weights = 1 / np.maximum(distance,1e-5)**2
        desired_y = (reference[near,1]*weights).sum(1)/weights.sum(1)
        # Transfer local height detail onto the original UV scaffold. Limit each
        # displacement by distance to the pinned surface and the edited column.
        rim_distance = cKDTree(xyz[fixed]).query(points)[0]
        limit = np.minimum(.45,.35*rim_distance)
        delta = np.clip(desired_y-points[:,1],-limit,limit)
        columns = {}
        for v in removed:
            columns.setdefault((v["x"],v["z"]),set()).add(v["y"])
        for i,(x,y,z) in enumerate(np.floor(points+.5).astype(int)):
            ys = columns[(x,z)]
            low = high = y
            while low-1 in ys: low -= 1
            while high+1 in ys: high += 1
            delta[i] = np.clip(delta[i],low-.5-points[i,1],high+.5-points[i,1])
        if np.max(np.abs(delta)) < 1e-5:
            raise GenerationError("Candidate produced no measurable local change.")
        offsets = np.zeros(len(xyz))
        offsets[movable] = delta
        patch_indices = self.indices[inside]
        a,b,c = self.position[patch_indices].transpose(1,0,2)
        old_normals = np.cross(b-a,c-a).astype(float)
        min_dot = .05*np.einsum("ij,ij->i",old_normals,old_normals)
        base_y = self.position[:,1].copy()
        for attempt in range(48):
            self.position[:,1] = base_y + (offsets[inverse]/64).astype("float32")
            a,b,c = self.position[patch_indices].transpose(1,0,2)
            new_normals = np.cross(b-a,c-a)
            bad = np.einsum("ij,ij->i",old_normals,new_normals) < min_dot
            if not bad.any():
                break
            # A sharp or nearly vertical facet can fold even for small vertical
            # shifts. Back off locally, treating coincident UV vertices together.
            affected = np.unique(inverse[patch_indices[bad]])
            offsets[affected] *= .5 if attempt < 24 else 0
        else:
            raise GenerationError("Could not fit the patch without folding a triangle.")
        if np.max(np.abs(self.position[:,1]-base_y))*64 < 1e-5:
            raise GenerationError("The candidate cannot safely change this patch.")
        self.replace(self.primitive["attributes"]["POSITION"],self.position)
        if "NORMAL" in self.primitive["attributes"]:
            index = self.primitive["attributes"]["NORMAL"]
            normals = self.array(index,"VEC3",{5126:"<f4"},3)
            a,b,c = self.position[self.indices[inside]].transpose(1,0,2)
            face_normals = np.cross(b-a,c-a)
            sums = np.zeros_like(normals)
            for corner in self.indices[inside].T:
                np.add.at(sums,corner,face_normals)
            lengths = np.linalg.norm(sums,axis=1)
            update = np.isin(inverse,movable) & (lengths>1e-12)
            normals[update] = sums[update]/lengths[update,None]
            self.replace(index,normals)
        self.write(destination)
