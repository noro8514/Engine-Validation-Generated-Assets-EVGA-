"""Runs inside Unreal with rendering on. Draws each asset and profiles the GPU.

The launcher installs this as the project's start-up script (init_unreal.py), so
the editor keeps ticking; it advances one step per frame and quits when done.
Unreal's ProfileGPU tables land in the log between EVGA_PROFILE markers, and
the launcher reads them from there.
"""
import json
import math
import os
import traceback

import unreal

with open(os.environ["EVGA_JOB"], encoding="utf-8") as f:
    JOB = json.load(f)
CFG = JOB["config"]["profile"]
WORLD = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
ACTORS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
EDITOR = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)


def console(command):
    unreal.SystemLibrary.execute_console_command(None, command)


def make_camera():
    camera = ACTORS.spawn_actor_from_class(unreal.SceneCapture2D, unreal.Vector(0, 0, 0))
    capture = camera.capture_component2d
    capture.set_editor_property("texture_target", unreal.RenderingLibrary.create_render_target2d(
        WORLD, CFG["width"], CFG["height"]))
    capture.set_editor_property("capture_every_frame", False)
    capture.set_editor_property("primitive_render_mode",
                                unreal.SceneCapturePrimitiveRenderMode.PRM_USE_SHOW_ONLY_LIST)
    return camera, capture


def import_asset(item):
    task = unreal.AssetImportTask()
    for key, value in {"filename": item["path"], "destination_path": f"/Game/EVGA/{item['id']}",
                       "automated": True, "async_": False, "save": False}.items():
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    meshes = [o for o in task.get_objects() if isinstance(o, unreal.StaticMesh)]
    for mesh in meshes:  # same state as the measurement pass
        nanite = EDITOR.get_nanite_settings(mesh)
        nanite.set_editor_property("enabled", False)
        EDITOR.set_nanite_settings(mesh, nanite)
    return meshes


def frame_asset(camera, capture, meshes):
    """Place a grid of copies facing the camera, and frame them so they fill the view.

    Several copies make the mesh's own cost outweigh the frame's fixed cost.
    """
    probe = ACTORS.spawn_actor_from_object(meshes[0], unreal.Vector(0, 0, 0))
    centre, extent = probe.get_actor_bounds(False)
    ACTORS.destroy_actor(probe)
    radius = max(extent.length(), 1e-3)
    side, step = CFG["grid"], 2.2 * radius
    placed = []
    for row in range(side):
        for column in range(side):
            offset = unreal.Vector(0, (column - (side - 1) / 2) * step, (row - (side - 1) / 2) * step)
            for mesh in meshes:
                placed.append(ACTORS.spawn_actor_from_object(mesh, offset.subtract(centre)))
    fov = capture.get_editor_property("fov_angle")
    distance = side * step / 2 / math.tan(math.radians(fov) / 2) * 1.1 + radius
    camera.set_actor_location(unreal.Vector(-distance, 0, 0), False, False)
    camera.set_actor_rotation(unreal.Rotator(0, 0, 0), False)
    capture.clear_show_only_components()
    for actor in placed:
        capture.show_only_actor_components(actor)
    return placed


class Profiler:
    def __init__(self):
        self.queue = list(JOB["assets"])
        self.camera, self.capture = make_camera()
        self.item, self.placed, self.frame = None, [], 0
        console("r.ProfileGPU.ShowUI 0")

    def finish_item(self, error=None):
        unreal.log(f"EVGA_PROFILE_END {self.item['id']}")
        for actor in self.placed:
            ACTORS.destroy_actor(actor)
        with open(self.item["result"], "w", encoding="utf-8") as f:
            json.dump({"error": error}, f)
        self.item, self.placed = None, []
        unreal.SystemLibrary.collect_garbage()

    def step(self):
        """One frame of work. Returns False when every asset is done."""
        if self.item is None:
            if not self.queue:
                return False
            self.item, self.frame = self.queue.pop(0), 0
            unreal.log(f"EVGA_PROFILE_BEGIN {self.item['id']}")
            open(self.item["started"], "w").close()
            meshes = import_asset(self.item)
            if not meshes:
                self.finish_item("nothing imported")
                return True
            self.placed = frame_asset(self.camera, self.capture, meshes)
            return True
        self.frame += 1
        warmup, repeats, gap = CFG["warmup_frames"], CFG["repeats"], 10
        if self.frame <= warmup + repeats * gap:
            index = self.frame - warmup
            if index > 0 and index % gap == 1:
                console("ProfileGPU")
            self.capture.capture_scene()  # rendered on the next frame, which is profiled
        elif self.frame > warmup + repeats * gap + 5:  # let the last table reach the log
            self.finish_item()
        return True


try:
    PROFILER = Profiler()
except Exception:
    unreal.SystemLibrary.quit_editor()  # otherwise the editor would wait forever
    raise


def tick(_):
    try:
        more = PROFILER.step()
    except Exception:
        unreal.log_error(traceback.format_exc())
        more = True
        if PROFILER.item is not None:
            PROFILER.finish_item(traceback.format_exc())
    if not more:
        unreal.unregister_slate_post_tick_callback(HANDLE)
        unreal.SystemLibrary.quit_editor()


HANDLE = unreal.register_slate_post_tick_callback(tick)
