"""Blender subprocess entry point. All passes share one camera and scene."""
import json
import math
from pathlib import Path
import sys


def main(config_path):
    import bpy
    from mathutils import Vector

    cfg = json.loads(config_path.read_bytes())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = 0.15
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (1, 1, 1, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.55

    def load(path):
        before = set(scene.objects)
        bpy.ops.import_scene.gltf(filepath=path, import_pack_images=True)
        imported = set(scene.objects) - before
        for obj in imported:
            if obj.type == "LIGHT":
                obj.hide_render = True
        return imported

    parent = load(cfg["parent"])
    camera = cfg["camera"]
    target = Vector(camera["target"])
    az, el = map(math.radians, (camera["azimuth_deg"], camera["elevation_deg"]))
    direction = Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)))
    bpy.ops.object.camera_add(location=target + camera["radius"] * direction)
    scene.camera = bpy.context.object
    scene.camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    scene.camera.data.lens = camera["lens_mm"]
    scene.render.resolution_x = scene.render.resolution_y = camera["resolution"]
    scene.render.resolution_percentage = 100
    for position in [(2, 1, 3), (-2, 1, 2), (0, -3, 2), (2, -2, 0), (-2, -1, 0), (0, 2, -2)]:
        bpy.ops.object.light_add(type="AREA", location=position)
        light = bpy.context.object
        light.rotation_euler = (target - light.location).to_track_quat("-Z", "Y").to_euler()
        light.data.energy = 65
        light.data.size = 2.5

    def render(name, samples):
        scene.cycles.samples = samples
        scene.render.filepath = str(config_path.parent / name)
        bpy.ops.render.render(write_still=True)

    render("parent.png", 32)
    sculpt = set()
    if cfg["sculpt"]:
        sculpt = load(cfg["sculpt"])
        clay = bpy.data.materials.new("Warm clay")
        clay.use_nodes = True
        shader = clay.node_tree.nodes["Principled BSDF"]
        shader.inputs["Base Color"].default_value = (0.26, 0.25, 0.24, 1)
        shader.inputs["Roughness"].default_value = 0.85
        for obj in sculpt:
            if obj.type == "MESH":
                obj.data.materials.clear()
                obj.data.materials.append(clay)
                for polygon in obj.data.polygons:
                    polygon.use_smooth = True
        render("clay.png", 32)
    for obj in parent | sculpt:
        obj.hide_render = True
    load(cfg["mask"])
    render("mask.png", 8)


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
