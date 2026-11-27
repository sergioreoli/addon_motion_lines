bl_info = {
    "name": "Motion Lines",
    "author": "Motion Lines Addon",
    "version": (1, 4, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar (N) > Motion Lines",
    "description": "Adds anime-style speed lines to any mesh using Geometry Nodes",
    "category": "Object",
}

import bpy
import numpy as np
from bpy.props import FloatProperty, FloatVectorProperty, IntProperty
from mathutils import Vector

TREE_NAME = "MotionLines_GN_v4"
MAT_NAME = "MotionLines_Mat"
MOD_NAME = "MotionLines"
ATTR_NAME = "line_color"

# Default values (relative to object size: a radius-1 sphere is the reference)
DEFAULTS = dict(
    color=(0.03, 0.01, 0.03),
    direction=(0.0, -1.0, 0.0),
    density=4.0,
    length_min=1.5,
    length_max=5.0,
    thickness=0.025,
    speed=0.12,
    loop_distance=6.0,
    seed=3,
    max_lines=1000,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def local_size(obj):
    """Largest local extent of the ORIGINAL mesh (a radius-1 sphere gives 2).

    Reads the mesh data directly instead of obj.bound_box, because bound_box can
    reflect the evaluated result (including the lines themselves), which makes
    the size grow every time settings are rewritten.
    """
    if obj.mode == 'EDIT':
        obj.update_from_editmode()
    me = obj.data
    n = len(me.vertices)
    if n == 0:
        return 2.0
    co = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    ext = float((co.max(axis=0) - co.min(axis=0)).max())
    return max(ext, 1e-6)


def get_line_material():
    """Emission material that reads its color from the 'line_color' attribute."""
    mat = bpy.data.materials.get(MAT_NAME)
    if mat:
        return mat
    mat = bpy.data.materials.new(MAT_NAME)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    em = nt.nodes.new("ShaderNodeEmission")
    em.location = (200, 0)
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.location = (0, 0)
    attr.attribute_type = 'GEOMETRY'
    attr.attribute_name = ATTR_NAME
    nt.links.new(attr.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def get_tree():
    """Returns the shared Geometry Nodes group, building it if needed."""
    tree = bpy.data.node_groups.get(TREE_NAME)
    if tree:
        return tree

    tree = bpy.data.node_groups.new(TREE_NAME, "GeometryNodeTree")
    I = tree.inputs
    I.new("NodeSocketGeometry", "Geometry")

    s = I.new("NodeSocketColor", "Color")
    s.default_value = (0.03, 0.01, 0.03, 1.0)
    s = I.new("NodeSocketVector", "Direction")
    s.default_value = (0.0, -1.0, 0.0)
    s = I.new("NodeSocketFloat", "Density")
    s.default_value = 4.0
    s.min_value = 0.0
    s = I.new("NodeSocketFloat", "Length Min")
    s.default_value = 1.5
    s.min_value = 0.0
    s = I.new("NodeSocketFloat", "Length Max")
    s.default_value = 5.0
    s.min_value = 0.0
    s = I.new("NodeSocketFloat", "Thickness")
    s.default_value = 0.025
    s.min_value = 0.0
    s = I.new("NodeSocketFloat", "Speed")
    s.default_value = 0.12
    s = I.new("NodeSocketFloat", "Loop Distance")
    s.default_value = 6.0
    s.min_value = 0.001
    s = I.new("NodeSocketInt", "Seed")
    s.default_value = 3
    s = I.new("NodeSocketInt", "Max Lines")
    s.default_value = 1000
    s.min_value = 1
    s.max_value = 20000

    tree.outputs.new("NodeSocketGeometry", "Geometry")
    N, L = tree.nodes, tree.links

    def node(idname, x, y, label=None):
        n = N.new(idname)
        n.location = (x, y)
        if label:
            n.label = label
        return n

    gin = node("NodeGroupInput", -1500, 0)
    gout = node("NodeGroupOutput", 2300, 0)

    # --- Points on the surface ---
    distribute = node("GeometryNodeDistributePointsOnFaces", -1150, 250)
    distribute.distribute_method = 'RANDOM'
    L.new(gin.outputs["Geometry"], distribute.inputs["Mesh"])

    # --- Safety cap: density is clamped so the point count never exceeds Max Lines ---
    face_area = node("GeometryNodeInputMeshFaceArea", -1500, 600, "Face area")
    area_stat = node("GeometryNodeAttributeStatistic", -1300, 600, "Total area")
    area_stat.data_type = 'FLOAT'
    area_stat.domain = 'FACE'
    L.new(gin.outputs["Geometry"], area_stat.inputs["Geometry"])
    stat_in = next(x for x in area_stat.inputs
                   if x.name == "Attribute" and x.type == 'VALUE')
    L.new(face_area.outputs["Area"], stat_in)
    stat_sum = next(x for x in area_stat.outputs
                    if x.name == "Sum" and x.type == 'VALUE')

    area_safe = node("ShaderNodeMath", -1150, 600, "Area (min 1e-6)")
    area_safe.operation = 'MAXIMUM'
    area_safe.inputs[1].default_value = 1e-6
    L.new(stat_sum, area_safe.inputs[0])

    cap_div = node("ShaderNodeMath", -1150, 450, "Max Lines / Area")
    cap_div.operation = 'DIVIDE'
    L.new(gin.outputs["Max Lines"], cap_div.inputs[0])
    L.new(area_safe.outputs[0], cap_div.inputs[1])

    eff_density = node("ShaderNodeMath", -1150, 300, "Effective density")
    eff_density.operation = 'MINIMUM'
    L.new(gin.outputs["Density"], eff_density.inputs[0])
    L.new(cap_div.outputs[0], eff_density.inputs[1])
    L.new(eff_density.outputs[0], distribute.inputs["Density"])
    L.new(gin.outputs["Seed"], distribute.inputs["Seed"])

    # Seed offsets so each random node differs
    seed_a = node("ShaderNodeMath", -1150, -650, "Seed + 11")
    seed_a.operation = 'ADD'
    seed_a.inputs[1].default_value = 11
    L.new(gin.outputs["Seed"], seed_a.inputs[0])

    seed_b = node("ShaderNodeMath", -1150, -800, "Seed + 5")
    seed_b.operation = 'ADD'
    seed_b.inputs[1].default_value = 5
    L.new(gin.outputs["Seed"], seed_b.inputs[0])

    # --- Looping animation ---
    time = node("GeometryNodeInputSceneTime", -1150, -300)

    rnd_phase = node("FunctionNodeRandomValue", -900, -550, "Random phase")
    rnd_phase.data_type = 'FLOAT'
    rnd_phase.inputs[2].default_value = 0.0
    L.new(gin.outputs["Loop Distance"], rnd_phase.inputs[3])
    L.new(seed_a.outputs[0], rnd_phase.inputs["Seed"])

    mul_speed = node("ShaderNodeMath", -900, -300, "Frame * Speed")
    mul_speed.operation = 'MULTIPLY'
    L.new(time.outputs["Frame"], mul_speed.inputs[0])
    L.new(gin.outputs["Speed"], mul_speed.inputs[1])

    add_phase = node("ShaderNodeMath", -700, -300, "+ Phase")
    add_phase.operation = 'ADD'
    L.new(mul_speed.outputs[0], add_phase.inputs[0])
    L.new(rnd_phase.outputs[1], add_phase.inputs[1])

    wrap = node("ShaderNodeMath", -500, -300, "Wrap")
    wrap.operation = 'WRAP'
    wrap.inputs[2].default_value = 0.0
    L.new(add_phase.outputs[0], wrap.inputs[0])
    L.new(gin.outputs["Loop Distance"], wrap.inputs[1])

    dir_norm = node("ShaderNodeVectorMath", -700, -200, "Normalize direction")
    dir_norm.operation = 'NORMALIZE'
    L.new(gin.outputs["Direction"], dir_norm.inputs[0])

    scale_vec = node("ShaderNodeVectorMath", -300, -250, "Direction * t")
    scale_vec.operation = 'SCALE'
    L.new(dir_norm.outputs[0], scale_vec.inputs[0])
    L.new(wrap.outputs[0], scale_vec.inputs[3])

    set_pos = node("GeometryNodeSetPosition", -700, 250)
    L.new(distribute.outputs["Points"], set_pos.inputs["Geometry"])
    L.new(scale_vec.outputs[0], set_pos.inputs["Offset"])

    # --- Base line + instances ---
    line = node("GeometryNodeCurvePrimitiveLine", -700, 0, "Base line")
    line.mode = 'POINTS'
    line.inputs["Start"].default_value = (0, 0, 0)
    line.inputs["End"].default_value = (0, 0, 1)

    align = node("FunctionNodeAlignEulerToVector", -700, -150)
    align.axis = 'Z'
    L.new(dir_norm.outputs[0], align.inputs["Vector"])

    comb_min = node("ShaderNodeCombineXYZ", -900, -850, "Length Min")
    comb_min.inputs["X"].default_value = 1.0
    comb_min.inputs["Y"].default_value = 1.0
    L.new(gin.outputs["Length Min"], comb_min.inputs["Z"])

    comb_max = node("ShaderNodeCombineXYZ", -900, -1000, "Length Max")
    comb_max.inputs["X"].default_value = 1.0
    comb_max.inputs["Y"].default_value = 1.0
    L.new(gin.outputs["Length Max"], comb_max.inputs["Z"])

    rnd_len = node("FunctionNodeRandomValue", -650, -900, "Random length")
    rnd_len.data_type = 'FLOAT_VECTOR'
    L.new(comb_min.outputs[0], rnd_len.inputs[0])
    L.new(comb_max.outputs[0], rnd_len.inputs[1])
    L.new(seed_b.outputs[0], rnd_len.inputs["Seed"])

    inst = node("GeometryNodeInstanceOnPoints", -200, 250)
    L.new(set_pos.outputs["Geometry"], inst.inputs["Points"])
    L.new(line.outputs["Curve"], inst.inputs["Instance"])
    L.new(align.outputs["Rotation"], inst.inputs["Rotation"])
    L.new(rnd_len.outputs[0], inst.inputs["Scale"])

    realize = node("GeometryNodeRealizeInstances", 50, 250)
    L.new(inst.outputs["Instances"], realize.inputs["Geometry"])

    # --- Tapered ends ---
    sp = node("GeometryNodeSplineParameter", 50, -100)

    fcurve = node("ShaderNodeFloatCurve", 270, -100, "Taper")
    cmap = fcurve.mapping
    pts = cmap.curves[0].points
    pts[0].location = (0.0, 0.0)
    pts[1].location = (1.0, 0.0)
    pts.new(0.5, 1.0)
    cmap.update()
    L.new(sp.outputs["Factor"], fcurve.inputs["Factor"])

    mul_thick = node("ShaderNodeMath", 500, -100, "* Thickness")
    mul_thick.operation = 'MULTIPLY'
    L.new(fcurve.outputs[0], mul_thick.inputs[0])
    L.new(gin.outputs["Thickness"], mul_thick.inputs[1])

    resample = node("GeometryNodeResampleCurve", 280, 250, "Resample")
    resample.mode = 'COUNT'
    resample.inputs["Count"].default_value = 12
    L.new(realize.outputs[0], resample.inputs["Curve"])

    set_radius = node("GeometryNodeSetCurveRadius", 500, 250)
    L.new(resample.outputs["Curve"], set_radius.inputs["Curve"])
    L.new(mul_thick.outputs[0], set_radius.inputs["Radius"])

    # --- Volume ---
    circle = node("GeometryNodeCurvePrimitiveCircle", 500, 50, "Profile")
    circle.inputs["Resolution"].default_value = 4
    circle.inputs["Radius"].default_value = 1.0

    c2m = node("GeometryNodeCurveToMesh", 760, 250)
    L.new(set_radius.outputs["Curve"], c2m.inputs["Curve"])
    L.new(circle.outputs["Curve"], c2m.inputs["Profile Curve"])

    # --- Color as attribute (read by the material) ---
    store = node("GeometryNodeStoreNamedAttribute", 1020, 250, "Store color")
    store.data_type = 'FLOAT_COLOR'
    store.domain = 'POINT'
    store.inputs["Name"].default_value = ATTR_NAME
    value_sock = next(x for x in store.inputs if x.name == "Value" and x.type == 'RGBA')
    L.new(c2m.outputs["Mesh"], store.inputs["Geometry"])
    L.new(gin.outputs["Color"], value_sock)

    set_mat = node("GeometryNodeSetMaterial", 1320, 250)
    set_mat.inputs["Material"].default_value = get_line_material()
    L.new(store.outputs["Geometry"], set_mat.inputs["Geometry"])

    # --- Join with the original mesh ---
    join = node("GeometryNodeJoinGeometry", 1900, 0)
    L.new(gin.outputs["Geometry"], join.inputs["Geometry"])
    L.new(set_mat.outputs["Geometry"], join.inputs["Geometry"])
    L.new(join.outputs["Geometry"], gout.inputs[0])

    return tree


def _color_update(self, context):
    """Called when the color picker changes: pushes the color into the modifier."""
    mod = self.modifiers.get(MOD_NAME)
    if mod and mod.node_group:
        c = self.motion_lines_color
        ident = mod.node_group.inputs["Color"].identifier
        mod[ident] = (c[0], c[1], c[2], 1.0)
        self.update_tag()


def write_settings(obj, mod, st):
    """Writes settings (relative to object size) into the modifier inputs."""
    tree = mod.node_group
    k = local_size(obj) / 2.0
    c = st["color"]
    values = {
        "Color": (c[0], c[1], c[2], 1.0),
        "Direction": tuple(st["direction"]),
        "Density": st["density"] / (k * k),
        "Length Min": st["length_min"] * k,
        "Length Max": st["length_max"] * k,
        "Thickness": st["thickness"] * k,
        "Speed": st["speed"] * k,
        "Loop Distance": st["loop_distance"] * k,
        "Seed": st["seed"],
        "Max Lines": int(st["max_lines"]),
    }
    for name, val in values.items():
        mod[tree.inputs[name].identifier] = val
    obj.motion_lines_color = tuple(c[:3])  # keeps the color picker in sync
    obj.update_tag()


def remove_motion_lines(obj):
    mod = obj.modifiers.get(MOD_NAME)
    if mod:
        obj.modifiers.remove(mod)
        return True
    return False


# ----------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------
class MOTIONLINES_OT_add(bpy.types.Operator):
    bl_idname = "object.add_motion_lines"
    bl_label = "Add Motion Lines"
    bl_description = "Add motion lines to the selected mesh objects"
    bl_options = {'REGISTER', 'UNDO'}

    line_color: FloatVectorProperty(
        name="Color", subtype='COLOR', size=3, min=0.0, max=1.0,
        default=DEFAULTS["color"])
    direction: FloatVectorProperty(
        name="Direction", size=3, default=DEFAULTS["direction"],
        description="Line direction in the object's local space")
    density: FloatProperty(
        name="Density", default=4.0, min=0.0,
        description="Amount of lines (relative to object size)")
    length_min: FloatProperty(name="Length Min", default=1.5, min=0.0,
                              description="Relative to object size")
    length_max: FloatProperty(name="Length Max", default=5.0, min=0.0,
                              description="Relative to object size")
    thickness: FloatProperty(name="Thickness", default=0.025, min=0.0,
                             description="Relative to object size")
    speed: FloatProperty(name="Speed", default=0.12,
                         description="Movement per frame (relative to object size)")
    loop_distance: FloatProperty(name="Loop Distance", default=6.0, min=0.001,
                                 description="Relative to object size")
    seed: IntProperty(name="Seed", default=3)
    max_lines: IntProperty(
        name="Max Lines", default=DEFAULTS["max_lines"], min=1, max=20000,
        description="Hard cap on the number of lines (protects against running out of memory)")

    @classmethod
    def poll(cls, context):
        return any(o.type == 'MESH' for o in context.selected_objects)

    def execute(self, context):
        tree = get_tree()
        count = 0
        for obj in context.selected_objects:
            if obj.type != 'MESH':
                continue
            remove_motion_lines(obj)

            mod = obj.modifiers.new(MOD_NAME, 'NODES')
            mod.node_group = tree
            write_settings(obj, mod, dict(
                color=tuple(self.line_color),
                direction=tuple(self.direction),
                density=self.density,
                length_min=self.length_min,
                length_max=self.length_max,
                thickness=self.thickness,
                speed=self.speed,
                loop_distance=self.loop_distance,
                seed=self.seed,
                max_lines=self.max_lines,
            ))
            count += 1

        self.report({'INFO'}, f"Motion Lines added to {count} object(s)")
        return {'FINISHED'}


class MOTIONLINES_OT_remove(bpy.types.Operator):
    bl_idname = "object.remove_motion_lines"
    bl_label = "Remove Motion Lines"
    bl_description = "Remove motion lines from the selected objects"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(o.modifiers.get(MOD_NAME) for o in context.selected_objects)

    def execute(self, context):
        n = 0
        for obj in context.selected_objects:
            if remove_motion_lines(obj):
                n += 1
        tree = bpy.data.node_groups.get(TREE_NAME)
        if tree and tree.users == 0:
            bpy.data.node_groups.remove(tree)
        self.report({'INFO'}, f"Motion Lines removed from {n} object(s)")
        return {'FINISHED'}


# ----------------------------------------------------------------------
# Panel
# ----------------------------------------------------------------------
class MOTIONLINES_OT_set_direction(bpy.types.Operator):
    bl_idname = "object.set_motion_lines_direction"
    bl_label = "Set Direction"
    bl_description = "Set the motion lines direction along the object's local X or Y axis"
    bl_options = {'REGISTER', 'UNDO'}

    axis: bpy.props.EnumProperty(
        items=[('POS_X', "+X", "Lines point toward +X"),
               ('NEG_X', "-X", "Lines point toward -X"),
               ('POS_Y', "+Y", "Lines point toward +Y"),
               ('NEG_Y', "-Y", "Lines point toward -Y")],
        default='NEG_Y', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return any(o.modifiers.get(MOD_NAME) for o in context.selected_objects)

    def execute(self, context):
        value = {
            'POS_X': (1.0, 0.0, 0.0),
            'NEG_X': (-1.0, 0.0, 0.0),
            'POS_Y': (0.0, 1.0, 0.0),
            'NEG_Y': (0.0, -1.0, 0.0),
        }[self.axis]
        for obj in context.selected_objects:
            mod = obj.modifiers.get(MOD_NAME)
            if mod and mod.node_group:
                mod[mod.node_group.inputs["Direction"].identifier] = value
                obj.update_tag()
        return {'FINISHED'}


class MOTIONLINES_OT_reset(bpy.types.Operator):
    bl_idname = "object.reset_motion_lines"
    bl_label = "Reset to Defaults"
    bl_description = "Reset all Motion Lines settings of the selected objects to their defaults"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(o.modifiers.get(MOD_NAME) for o in context.selected_objects)

    def execute(self, context):
        n = 0
        for obj in context.selected_objects:
            mod = obj.modifiers.get(MOD_NAME)
            if mod and mod.node_group:
                write_settings(obj, mod, DEFAULTS)
                n += 1
        self.report({'INFO'}, f"Motion Lines reset on {n} object(s)")
        return {'FINISHED'}


class MOTIONLINES_PT_panel(bpy.types.Panel):
    bl_label = "Motion Lines"
    bl_idname = "MOTIONLINES_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Motion Lines"

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.operator("object.add_motion_lines", icon='FORCE_WIND')
        col.operator("object.remove_motion_lines", icon='X')

        obj = context.active_object
        mod = obj.modifiers.get(MOD_NAME) if obj else None
        if mod and mod.node_group:
            box = layout.box()
            box.label(text=f"Settings: {obj.name}", icon='MODIFIER')
            col = box.column()
            # Standard Blender color picker (RGB / HSV / Hex + eyedropper)
            col.prop(obj, "motion_lines_color", text="Color")
            col.separator()
            for sock in mod.node_group.inputs:
                if sock.type == 'GEOMETRY' or sock.name == "Color":
                    continue
                col.prop(mod, f'["{sock.identifier}"]', text=sock.name)
            col.separator()
            col.label(text="Direction (local):")
            row = col.row(align=True)
            op = row.operator("object.set_motion_lines_direction", text="+X")
            op.axis = 'POS_X'
            op = row.operator("object.set_motion_lines_direction", text="-X")
            op.axis = 'NEG_X'
            row = col.row(align=True)
            op = row.operator("object.set_motion_lines_direction", text="+Y")
            op.axis = 'POS_Y'
            op = row.operator("object.set_motion_lines_direction", text="-Y")
            op.axis = 'NEG_Y'
            box.separator()
            box.operator("object.reset_motion_lines", icon='LOOP_BACK')
        else:
            layout.label(text="Select a mesh and click Add.", icon='INFO')


# ----------------------------------------------------------------------
# Registration
# ----------------------------------------------------------------------
classes = (
    MOTIONLINES_OT_add,
    MOTIONLINES_OT_remove,
    MOTIONLINES_OT_set_direction,
    MOTIONLINES_OT_reset,
    MOTIONLINES_PT_panel,
)


def register():
    bpy.types.Object.motion_lines_color = FloatVectorProperty(
        name="Color", subtype='COLOR', size=3, min=0.0, max=1.0,
        default=DEFAULTS["color"], update=_color_update,
        description="Color of the motion lines")
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    del bpy.types.Object.motion_lines_color


if __name__ == "__main__":
    register()
