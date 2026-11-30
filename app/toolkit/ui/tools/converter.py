"""Batch Converter: photos (incl. iPhone HEIC), video and audio to everyday formats."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from ... import mediaops
from ...proc import ToolError
from ..helpmode import set_help
from ..jobtool import JobTool
from .common import check, column, combo, label, pair, row

TARGETS = [("auto", "Automatic (JPG / MP4 / MP3)"), ("jpg", "JPG photo"), ("png", "PNG image"),
           ("webp", "WEBP image"), ("mp4", "MP4 video"), ("mp3", "MP3 audio"), ("wav", "WAV audio"),
           ("m4a", "M4A audio")]


class ConverterTool(JobTool):
    key = "convert"
    title = "Batch Converter"
    icon_name = "convert"
    accepts = ("image", "video", "audio")
    verb = "Convert"
    concurrency = 3
    empty_title = "Drop photos, videos or audio to convert"
    empty_hint = ("iPhone HEIC → JPG, MOV → MP4, WAV → MP3, and resizing photos for the newsletter or website. "
                  "Drop a whole folder's worth at once.")

    def build_options(self):
        self.target = combo(TARGETS, "cv_target", "auto", 250)
        set_help(self.target, "Convert to",
                 "Automatic turns photos into JPG, videos into MP4 and audio into MP3. Or pick one format for "
                 "everything, e.g. MP3 to pull the sound out of videos.")
        self.resize = combo([(0, "Original size"), (3840, "Large (3840 px)"), (1920, "Medium (1920 px)"),
                             (1280, "Web (1280 px)"), (800, "Small (800 px)")], "cv_resize", 0, 170)
        set_help(self.resize, "Photo size", "Limits the longest side of each photo. 1920 px is plenty for "
                                            "screens and newsletters and makes much smaller files.")
        self.quality = combo([(92, "High quality"), (85, "Good (recommended)"), (72, "Smaller files")],
                             "cv_quality", 85, 170)
        self.strip = check("Remove location && camera details", "cv_strip", True, "Privacy",
                           "Removes GPS location, phone model and other hidden details from photos. "
                           "Recommended before sharing photos of students.")
        self.maxh = combo([(0, "Keep resolution"), (1080, "1080p max"), (720, "720p max")], "cv_maxh", 0, 150)
        set_help(self.maxh, "Video resolution", "Optionally shrink videos while converting.")
        self.img_row = QWidget()
        self.img_row.setLayout(row(pair("Photos", self.resize), self.quality, self.strip))
        self.vid_row = QWidget()
        self.vid_row.setLayout(row(pair("Videos", self.maxh)))
        self.target.currentIndexChanged.connect(self._sync)
        self._sync()
        return column(row(pair("Convert to", self.target)), self.img_row, self.vid_row)

    def _sync(self) -> None:
        t = self.target.currentData()
        self.img_row.setVisible(t in ("auto", "jpg", "png", "webp"))
        self.vid_row.setVisible(t in ("auto", "mp4"))

    def current_options(self) -> dict:
        return {"target": self.target.currentData(), "resize": self.resize.currentData() or None,
                "quality": self.quality.currentData(), "strip": self.strip.isChecked(),
                "maxh": self.maxh.currentData() or None}

    def process(self, job, progress, token):
        o = job.extra["opts"]
        t = o["target"]
        if t == "auto":
            t = {"image": "jpg", "video": "mp4", "audio": "mp3"}.get(job.kind, "mp4")
        out_dir = job.extra["out_dir"]
        if job.kind == "image":
            if t not in mediaops.IMAGE_TARGETS:
                raise ToolError("A photo can't become a video or audio file. Choose JPG, PNG or WEBP.")
            progress(-1, "Converting photo…")
            return [mediaops.convert_image(job.path_obj, out_dir, t, o["resize"], o["quality"], o["strip"],
                                           name=job.name)]
        if t in mediaops.IMAGE_TARGETS:
            raise ToolError("Videos and audio can't become photos. Choose MP4, MP3, WAV or M4A.")
        return [mediaops.convert_media(job.path_obj, out_dir, t, o["maxh"], progress, token, name=job.name)]
