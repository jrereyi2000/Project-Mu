"""Render one base head from a painted `_color` texture, headless (`CYBERFACE_TIER_T_PLAN.md` §2.8).

Run by Blender, never imported by the pipeline::

    blender -b -P headshots/facescan/blender_render.py -- <mesh.fbx> <color.png> <out.png> <size> <view>

`view` is `front`, `three_quarter` or `side`, or `front_uv`: the front camera, with the head drawn as
an emission of its own texture coordinates (R = u, G = v, B = a 0.5 probe, alpha 0 off the head,
the eyes hidden, no filtering, 16-bit, raw colour). Each pixel of a `front_uv` image names the texel
the front render shows there, which is how `project.py` back-projects a front-view photo onto the UV
sheet. The probe lets the reader detect and undo a display curve if this Blender build applies one
to a raw pass; `<color.png>` is still required (the head is framed from the same objects) but not drawn. The script clears the scene, imports the FBX, puts the
painted PNG on the mesh's Principled BSDF base colour (creating a simple material when the FBX has
none), frames the head with a camera, adds a neutral three-point sun rig (no HDRI, no network) and
renders EEVEE — falling back to Cycles on the CPU when EEVEE is unavailable — then saves a square PNG.

Dependency-free apart from `bpy`/`mathutils`: it runs inside Blender's own Python, not the repo's. A
missing input, an unreadable FBX or a render that writes no file exits non-zero with a message on
stderr; `preview.render_player` turns that into one failed player row instead of a crashed run.
"""
from __future__ import annotations

import json
import math
import os
import sys

VIEWS = ("front", "three_quarter", "side", "front_uv")
#: The views that draw texture coordinates instead of the texture.
UV_VIEWS = {"front_uv": "front"}
#: Camera angle around the head, in radians, from the front (-Y) toward the head's right (+X).
VIEW_ANGLES = {"front": 0.0, "three_quarter": math.radians(35.0), "side": math.radians(90.0)}
#: Camera distance as a multiple of the head's largest bounding-box dimension.
FRAMING = 2.2


def _fail(message: str, code: int = 2) -> None:
    """One clear line on stderr and a non-zero exit (the caller reports it per player)."""
    sys.stderr.write(f"blender_render: {message}\n")
    sys.stderr.flush()
    sys.exit(code)


def _argv() -> list[str]:
    """The arguments after Blender's own `--` separator."""
    args = sys.argv[1:]
    if "--" in args:
        return args[args.index("--") + 1:]
    return args


def _parse_argv(argv: list[str]) -> tuple[str, str, str, int, str]:
    if len(argv) < 5:
        _fail(
            "usage: blender -b -P blender_render.py -- <mesh.fbx> <color.png> <out.png> <size> <view>"
        )
    mesh, color, out, size_text, view = argv[:5]
    if not os.path.isfile(mesh):
        _fail(f"mesh not found: {mesh}")
    if not os.path.isfile(color):
        _fail(f"painted texture not found: {color}")
    try:
        size = int(size_text)
    except (TypeError, ValueError):
        _fail(f"size must be a whole number of pixels, got {size_text!r}")
    if size <= 0:
        _fail(f"size must be positive, got {size}")
    if view not in VIEWS:
        _fail(f"unknown view {view!r}: choose from {', '.join(VIEWS)}")
    if not out.strip():
        _fail("no output path")
    return mesh, color, out, size, view


def _get_or_create_bsdf(material):
    """Ensure `material` has a Principled BSDF node tree and return `(nodes, links, bsdf)`."""
    material.use_nodes = True
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    bsdf = next((node for node in nodes if node.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nodes.clear()
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        output = nodes.new("ShaderNodeOutputMaterial")
        links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return nodes, links, bsdf


def _ensure_principled(material, image):
    """Give `material` a Principled BSDF whose base colour is `image`, keeping any it already has."""
    nodes, links, bsdf = _get_or_create_bsdf(material)
    texture = next(
        (node for node in nodes
         if node.type == "TEX_IMAGE" and getattr(node, "image", None) is image),
        None,
    )
    if texture is None:
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
    links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
    try:
        bsdf.inputs["Roughness"].default_value = 0.65
        bsdf.inputs["Metallic"].default_value = 0.0
    except KeyError:  # an unusual Blender build: the base colour is what this render needs
        pass
    return material


def _painted_material(bpy, image, name="mu_facescan_paint"):
    material = bpy.data.materials.new(name)
    return _ensure_principled(material, image)


#: The eye shader's forward direction (the front camera looks along +Y at the head) and the cosines
#: at which the iris and the pupil begin: the eyes look straight ahead in a head's bind pose.
EYE_FORWARD = (0.0, -1.0, 0.0)
IRIS_COS = 0.955   # ~17 degrees off the gaze
PUPIL_COS = 0.988  # ~9 degrees
SCLERA = (0.78, 0.76, 0.72, 1.0)
IRIS = (0.12, 0.07, 0.04, 1.0)
PUPIL = (0.01, 0.01, 0.01, 1.0)


def _cornea_material(bpy, name="mu_facescan_cornea"):
    """An eye material with a sclera, a dark-brown iris and a pupil, so a render is not blank-eyed.

    The game draws the eyes from their own texture, which Tier T never exports; a white eyeball
    reads to a face recogniser as a different face, and it did so equally for every render, which
    hid how much of a likeness the head carried (M-2466 item 4). The iris is procedural: where the
    eye's surface normal faces the gaze (`EYE_FORWARD`) the colour ramps from sclera to iris
    (`IRIS_COS`) to pupil (`PUPIL_COS`). A build without the nodes keeps the pale neutral eye.
    """
    material = bpy.data.materials.new(name)
    nodes, links, bsdf = _get_or_create_bsdf(material)
    try:
        bsdf.inputs["Base Color"].default_value = SCLERA
        bsdf.inputs["Roughness"].default_value = 0.25
        bsdf.inputs["Metallic"].default_value = 0.0
    except KeyError:
        pass
    try:
        geometry = nodes.new("ShaderNodeNewGeometry")
        facing = nodes.new("ShaderNodeVectorMath")
        facing.operation = "DOT_PRODUCT"
        facing.inputs[1].default_value = EYE_FORWARD
        ramp = nodes.new("ShaderNodeValToRGB")
        elements = ramp.color_ramp.elements
        elements[0].position, elements[0].color = IRIS_COS - 0.004, SCLERA
        elements[1].position, elements[1].color = IRIS_COS, IRIS
        stop = elements.new(PUPIL_COS - 0.002)
        stop.color = IRIS
        pupil = elements.new(PUPIL_COS)
        pupil.color = PUPIL
        links.new(geometry.outputs["Normal"], facing.inputs[0])
        links.new(facing.outputs["Value"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    except (AttributeError, KeyError, RuntimeError, TypeError):
        pass
    return material


def _assign_single_material(objects, material):
    for obj in objects:
        data = obj.data
        if not data.materials:
            data.materials.append(material)
        else:
            for slot_index in range(len(data.materials)):
                data.materials[slot_index] = material


def _partition_meshes(objects):
    """Select LOD0 (falling back to all meshes), then split into `(head_objs, eye_objs)` and hide the rest."""
    lod0 = [obj for obj in objects if "lod.000" in obj.name.lower()]
    if lod0:
        lod0_ids = {id(obj) for obj in lod0}
        for obj in objects:
            if id(obj) not in lod0_ids:
                obj.hide_render = True
        active = lod0
    else:
        active = list(objects)

    head_objs = [obj for obj in active if "head" in obj.name.lower()]
    if not head_objs:
        return list(active), []

    head_ids = {id(obj) for obj in head_objs}
    eye_objs = []
    for obj in active:
        if id(obj) in head_ids:
            continue
        if "eyes" in obj.name.lower():
            eye_objs.append(obj)
        else:
            obj.hide_render = True
    return head_objs, eye_objs


def _apply_texture(bpy, objects, image):
    """Put `image` on every mesh's base colour, creating a material where the FBX carries none."""
    fallback = None
    for obj in objects:
        data = obj.data
        if not data.materials:
            fallback = fallback or _painted_material(bpy, image)
            data.materials.append(fallback)
            continue
        for slot_index, material in enumerate(data.materials):
            if material is None:
                fallback = fallback or _painted_material(bpy, image)
                data.materials[slot_index] = fallback
            else:
                _ensure_principled(material, image)


def _uv_material(bpy, name="mu_facescan_uv"):
    """Emission of the UV coordinates (u, v, 0.5 probe): unlit, so the value is the coordinate."""
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    coords = nodes.new("ShaderNodeTexCoord")
    split = nodes.new("ShaderNodeSeparateXYZ")
    join = nodes.new("ShaderNodeCombineXYZ")
    join.inputs[2].default_value = 0.5  # the probe `project.read_uv_pass` decodes against
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Strength"].default_value = 1.0
    output = nodes.new("ShaderNodeOutputMaterial")
    links.new(coords.outputs["UV"], split.inputs[0])
    links.new(split.outputs[0], join.inputs[0])
    links.new(split.outputs[1], join.inputs[1])
    links.new(join.outputs[0], emission.inputs["Color"])
    links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return material


def _setup_uv_pass(bpy, scene, head_objs, eye_objs):
    """Draw texture coordinates raw: no eyes, no lights' effect, no pixel filter, 16-bit RGBA."""
    for obj in eye_objs:
        obj.hide_render = True
    _assign_single_material(head_objs, _uv_material(bpy))
    _use_cycles(scene)
    try:
        scene.cycles.samples = 1
        scene.cycles.pixel_filter_type = "BOX"
        scene.cycles.filter_width = 0.01
        scene.cycles.use_denoising = False
    except AttributeError:
        pass
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "16"
    try:
        scene.view_settings.view_transform = "Raw"
        scene.view_settings.look = "None"
        scene.display_settings.display_device = "None"
    except (AttributeError, TypeError):
        try:
            scene.view_settings.view_transform = "Standard"
        except (AttributeError, TypeError):
            pass


def _world_bounds(objects):
    from mathutils import Vector

    corners = []
    for obj in objects:
        for corner in obj.bound_box:
            corners.append(obj.matrix_world @ Vector(corner))
    if not corners:
        return Vector((0.0, 0.0, 0.0)), Vector((1.0, 1.0, 1.0))
    low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    return (low + high) / 2.0, high - low


def _add_camera(bpy, scene, centre, dimensions, view):
    from mathutils import Vector

    data = bpy.data.cameras.new("mu_facescan_cam")
    data.lens = 50.0
    camera = bpy.data.objects.new("mu_facescan_cam", data)
    scene.collection.objects.link(camera)

    largest = max(float(dimensions.x), float(dimensions.y), float(dimensions.z), 1e-6)
    distance = largest * FRAMING
    data.clip_start = max(1e-6, min(0.01, distance * 0.01))
    data.clip_end = max(1000.0, distance * 100.0)
    angle = VIEW_ANGLES[view]
    offset = Vector((
        math.sin(angle) * distance,
        -math.cos(angle) * distance,
        distance * 0.10,
    ))
    camera.location = centre + offset
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    return camera


def _add_sun(bpy, scene, name, energy, rotation_degrees):
    """A sun lamp: its strength is distance-independent, so it survives any FBX scale."""
    data = bpy.data.lights.new(name, "SUN")
    data.energy = energy
    try:
        data.angle = math.radians(15.0)  # soft shadows on a skin preview
    except AttributeError:
        pass
    lamp = bpy.data.objects.new(name, data)
    lamp.rotation_euler = tuple(math.radians(angle) for angle in rotation_degrees)
    scene.collection.objects.link(lamp)
    return lamp


def _light_rig(bpy, scene):
    """Three-point key/fill/rim plus a dark neutral world: no HDRI, no network, no GPU needed."""
    _add_sun(bpy, scene, "mu_facescan_key", 4.0, (50.0, 0.0, 25.0))
    _add_sun(bpy, scene, "mu_facescan_fill", 1.5, (60.0, 0.0, -55.0))
    _add_sun(bpy, scene, "mu_facescan_rim", 3.0, (-60.0, 0.0, 10.0))

    world = bpy.data.worlds.new("mu_facescan_world")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs[0].default_value = (0.06, 0.06, 0.06, 1.0)
        background.inputs[1].default_value = 1.0
    scene.world = world


def _use_cycles(scene) -> str:
    scene.render.engine = "CYCLES"
    try:
        scene.cycles.device = "CPU"
        scene.cycles.samples = 32
    except AttributeError:
        pass
    return "CYCLES"


def _set_engine(scene) -> str:
    """EEVEE (Next on 4.2+, the classic engine before it), else Cycles on the CPU."""
    for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = candidate
            return candidate
        except (TypeError, ValueError):
            continue
    return _use_cycles(scene)


def _render(bpy, scene, out: str) -> str:
    """Render once with EEVEE, retrying on Cycles CPU when this build cannot start EEVEE.

    A scene already set to Cycles (the `front_uv` pass) renders on Cycles as it is."""
    if scene.render.engine == "CYCLES":
        bpy.ops.render.render(write_still=True)
        return "CYCLES"
    engine = _set_engine(scene)
    try:
        bpy.ops.render.render(write_still=True)
        return engine
    except Exception as exc:  # EEVEE unavailable headless (no GPU context) -> Cycles CPU
        if engine == "CYCLES":
            raise
        sys.stderr.write(f"blender_render: {engine} failed ({exc}); retrying on Cycles CPU\n")
        engine = _use_cycles(scene)
        bpy.ops.render.render(write_still=True)
        return engine


def main() -> None:
    mesh, color, out, size, view = _parse_argv(_argv())

    try:
        import bpy  # noqa: PLC0415 - exists only inside Blender
    except ImportError:
        _fail("this script must be run by Blender: blender -b -P blender_render.py -- ...")

    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(filepath=mesh)
        bpy.context.view_layer.update()

        scene = bpy.context.scene
        objects = [obj for obj in scene.objects if obj.type == "MESH"]
        if not objects:
            _fail(f"no mesh objects imported from {mesh}")

        head_objs, eye_objs = _partition_meshes(objects)

        uv_pass = view in UV_VIEWS
        if not uv_pass:
            image = bpy.data.images.load(color, check_existing=True)
            try:
                image.colorspace_settings.name = "sRGB"
            except (AttributeError, TypeError):
                pass
            _apply_texture(bpy, head_objs, image)
            if eye_objs:
                _assign_single_material(eye_objs, _cornea_material(bpy))

        centre, dimensions = _world_bounds(head_objs)
        _add_camera(bpy, scene, centre, dimensions, UV_VIEWS.get(view, view))
        _light_rig(bpy, scene)

        scene.render.resolution_x = size
        scene.render.resolution_y = size
        scene.render.resolution_percentage = 100
        scene.render.film_transparent = False
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.filepath = out
        try:
            scene.view_settings.view_transform = "Standard"  # the texture's own colours
        except (AttributeError, TypeError):
            pass
        if uv_pass:
            _setup_uv_pass(bpy, scene, head_objs, eye_objs)

        parent = os.path.dirname(os.path.abspath(out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        engine = _render(bpy, scene, out)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - report the type so a caller can name the failure
        _fail(f"{type(exc).__name__}: {exc}", code=1)

    if not os.path.isfile(out):
        _fail(f"render reported success but wrote no {out}", code=1)
    print(json.dumps({"ok": True, "out": out, "view": view, "size": size, "engine": engine}))


if __name__ == "__main__":
    main()
