"""Cameras, the clip library and video mode (benchmark design 2.6). Reads `controls.video`."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from api.routes import _body
from data import cameras as camera_data
from vision import clips as clip_library
from vision.video import UnknownId, VideoMode


def router(controls, cfg) -> APIRouter:
    r = APIRouter(prefix="/api")

    def mode(need_world=False):
        video = getattr(controls, "video", None)
        if video is not None:
            return video
        if need_world:
            raise HTTPException(503, "no live world: video mode needs the real simulation")
        # lists come from the files when no world runs; play stays unavailable
        return VideoMode(camera_data.load(), clip_library.load(), None, None, None)

    @r.get("/cameras")
    async def cameras():
        return mode().cameras()

    @r.get("/clips")
    async def clips():
        return mode().clips()

    @r.get("/clips/{clip_id}/media")
    async def media(clip_id: str):
        path = mode().media_path(clip_id)
        if path is None:
            raise HTTPException(404, "no media for this clip")
        return FileResponse(path)

    @r.post("/video/play")
    async def play(request: Request):
        body = await _body(request, {"camera_id", "clip_id"})
        camera_id, clip_id = body.get("camera_id"), body.get("clip_id")
        if not (isinstance(camera_id, str) and isinstance(clip_id, str)):
            raise HTTPException(400, "camera_id and clip_id are required")
        video = mode(need_world=True)
        try:
            return video.play(camera_id, clip_id)
        except UnknownId as why:
            raise HTTPException(400, str(why))

    return r
