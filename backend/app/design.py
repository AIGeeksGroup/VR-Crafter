"""A small bilingual structural brief, plus an image-conditioned relief surface."""

import base64
import io
import re
import unicodedata

from .generators import GenerationError

MATERIALS = {
    "walnut": ((0.24, 0.105, 0.045), 0, 0.68),
    "oak": ((0.56, 0.31, 0.12), 0, 0.60),
    "brass": ((0.55, 0.32, 0.09), 0.78, 0.27),
    "steel": ((0.33, 0.39, 0.44), 0.85, 0.24),
}
TINTS = {
    "blue": (0.14, 0.30, 0.38),
    "amber": (0.57, 0.27, 0.055),
    "green": (0.12, 0.37, 0.23),
    "smoke": (0.19, 0.22, 0.23),
}
WORDS = {
    "kind": {
        "open grille": r"open\s+grille|grille|lattice|镂空(?:的)?(?:栅格|窗格|窗)|格栅|栅格",
        "window": r"window(?:pane)?s?|窗户|窗框|窗子|窗",
    },
    "shape": {
        "arched": r"arch(?:ed)?|rounded.top|圆拱形?|拱形|拱顶|拱门式",
        "rectangular": r"rectangular|square|长方形|矩形|方形",
    },
    "material": {
        "walnut": r"walnut(?:\s+wood)?|胡桃木|核桃木",
        "oak": r"oak(?:\s+wood)?|橡木|原木|wood(?:en)?|木质|木制|木",
        "brass": r"brass|bronze|黄铜|青铜",
        "steel": r"stainless\s+steel|steel|不锈钢|钢",
    },
    "tint": {
        "amber": r"amber|honey.colou?red|琥珀色?|蜜糖色",
        "blue": r"blue|蓝色?",
        "green": r"green|绿色?",
        "smoke": r"smok(?:e|y)|灰色?|烟色",
    },
}


def parse_description(text):
    rest = unicodedata.normalize("NFKC", text).strip().lower()
    if not rest or len(rest) > 500:
        raise GenerationError("Enter a description of 1–500 characters.")
    if re.search(r"不要|不要用|别用|非|除了|without|\bnot\b|except", rest):
        raise GenerationError("Please describe the desired result positively, without exclusions.")
    spec = {}
    for field, choices in WORDS.items():
        for value, pattern in choices.items():
            if re.search(pattern, rest):
                if field in spec:
                    raise GenerationError(f"Ambiguous {field}. Specify one choice.")
                spec[field] = value
                rest = re.sub(pattern, " ", rest)
    if "kind" not in spec:
        raise GenerationError(
            "Describe a window or open grille, or switch to Image relief for a free-form motif."
        )
    if spec["kind"] == "open grille" and "tint" in spec:
        raise GenerationError(
            "An open grille has no pane tint. Choose a window or omit the pane color."
        )
    rest = re.sub(
        r"换成|改成|替换成|替换为|改为|做成|生成|请|希望|我要|我想要|这里|这块|这个|一扇|一个|装上|用|加上|配上|配|带有|带|的|玻璃|面板|材质|边框|框|色|把|和",
        "",
        rest,
    )
    rest = re.sub(
        r"\b(?:please|turn|convert|replace|make|build|generate|change|this|the|it|into|to|with|a|an|of|and|in|from|glass|glazing|pane|panes|frame|framed|finish|colored|coloured)\b",
        " ",
        rest,
    )
    unknown = re.sub(r"[\s.,，。:：;；!！、\-]+", " ", rest).strip()
    if unknown:
        raise GenerationError(
            "Unrecognized structural detail: "
            + unknown[:100]
            + ". Edit the brief or choose Image relief."
        )
    return {
        "kind": spec["kind"],
        "shape": spec.get("shape", "rectangular"),
        "material": spec.get("material", "brass"),
        "tint": spec.get("tint", "blue"),
    }


def arch_planes(bounds, axes):
    """Support lines of an elliptical arch; shared by cutting, classification and preview."""
    import numpy as np

    low = np.array(bounds[:3])[axes] - 0.5
    high = np.array(bounds[3:])[axes] + 0.5
    w, h = high - low
    center = np.array([(low[0] + high[0]) / 2, high[1] - h * 0.46])
    for angle in np.linspace(0, np.pi, 17)[1:-1]:
        normal = np.array([np.cos(angle) / (w / 2), np.sin(angle) / (h * 0.46)])
        length = np.linalg.norm(normal)
        yield normal / length, (1 + normal @ center) / length


def image_bytes(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def read_preview(encoded):
    from PIL import Image

    try:
        if not encoded or len(encoded) > 3200000:
            raise ValueError()
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG" or not (32 <= min(image.size) and max(image.size) <= 1024):
                raise ValueError()
            return image.convert("RGB")
    except Exception as exc:
        raise GenerationError("Invalid PNG preview (32–1024 pixels per side).") from exc


def grain(material):
    import numpy as np
    from PIL import Image

    y, x = np.mgrid[0:256, 0:256] / 256
    wave = np.sin(72 * np.pi * x + 3 * np.sin(2 * np.pi * y) + 1.6 * np.sin(10 * np.pi * x))
    rgb = np.array([112, 65, 39] if material == "walnut" else [177, 126, 75])
    return Image.fromarray(np.uint8(np.clip(rgb * (1 + 0.16 * wave[:, :, None]), 0, 255)))


def preview(spec):
    import numpy as np
    from PIL import Image

    n = 256
    iy, ix = np.mgrid[:n, :n]
    p = np.stack(((ix + 0.5) * 16 / n - 0.5, (n - iy - 0.5) * 16 / n - 0.5), axis=2)
    margin = np.min(8 - np.abs(p - 7.5), axis=2)
    if spec["shape"] == "arched":
        for normal, intercept in arch_planes([0, 0, 0, 15, 15, 15], [0, 1]):
            margin = np.minimum(margin, intercept - p @ normal)
    visible = margin > 0.65
    panes = (margin > 1.18) & (np.abs(p - 7.5).min(2) > 0.23)
    rgb = np.full((n, n, 3), 232, np.uint8)
    mat = spec["material"]
    srgb = lambda c: np.uint8(255 * np.clip(1.055 * np.array(c) ** (1 / 2.4) - 0.055, 0, 1))
    rgb[visible] = (
        np.asarray(grain(mat))[visible] if mat in ("oak", "walnut") else srgb(MATERIALS[mat][0])
    )
    rgb[panes] = srgb(TINTS[spec["tint"]]) if spec["kind"] == "window" else [79, 85, 88]
    return image_bytes(Image.fromarray(rgb))


def texture_material(mesh, name, image, metal, roughness):
    raw = image_bytes(image)
    mesh.binary.extend(bytes(-len(mesh.binary) % 4))
    view = len(mesh.doc["bufferViews"])
    mesh.doc["bufferViews"].append(dict(buffer=0, byteOffset=len(mesh.binary), byteLength=len(raw)))
    mesh.binary.extend(raw)
    idx = len(mesh.doc.setdefault("images", []))
    mesh.doc["images"].append(dict(bufferView=view, mimeType="image/png"))
    tex = len(mesh.doc.setdefault("textures", []))
    mesh.doc["textures"].append(dict(source=idx))
    return dict(
        name=name,
        doubleSided=True,
        pbrMetallicRoughness=dict(
            baseColorTexture=dict(index=tex), metallicFactor=metal, roughnessFactor=roughness
        ),
    )
