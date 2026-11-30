"""Video Compressor: shrink videos to a size that fits email, Teams or the web."""
from __future__ import annotations

from PySide6.QtWidgets import QLabel

from ... import mediaops
from ...settings import settings
from ..helpmode import set_help
from ..jobtool import JobTool
from ..widgets import NumberEdit
from .common import column, combo, label, pair, row


class CompressorTool(JobTool):
    key = "compress"
    title = "Video Compressor"
    icon_name = "compress"
    accepts = ("video", "audio")
    verb = "Compress"
    empty_title = "Drop videos to make them smaller"
    empty_hint = "Pick a target like “Email (under 25 MB)” and the right quality is worked out for you."

    def build_options(self):
        self.preset = combo([(k, v["label"]) for k, v in mediaops.COMPRESS_PRESETS.items()],
                            "cmp_preset", "email", 260)
        set_help(self.preset, "Target",
                 "Email: guarantees the file is under 25 MB (Outlook's limit). Teams/web: good-looking 720p. "
                 "Smaller: roughly halves the size. Custom: you choose the size in MB.")
        self.size = NumberEdit(float(settings.raw().value("cmp_size", 50)), 1, 4000, 0, "MB", 80)
        self.size.valueChanged.connect(lambda v: settings.set("cmp_size", v))
        self.size_lbl = label("Size")
        self.maxh = combo([(0, "Automatic"), (1080, "1080p max"), (720, "720p max"), (480, "480p max")],
                          "cmp_maxh", 0, 140)
        set_help(self.maxh, "Maximum resolution", "Automatic picks the sharpest size that fits the target. "
                                                   "Choose a limit to force smaller dimensions.")
        self.hint = QLabel()
        self.hint.setProperty("muted", True)
        self.preset.currentIndexChanged.connect(self._sync)
        self._sync()
        return column(row(pair("Target", self.preset), self.size_lbl, self.size, pair("Resolution", self.maxh)),
                      self.hint)

    def _sync(self) -> None:
        custom = self.preset.currentData() == "custom"
        self.size.setVisible(custom)
        self.size_lbl.setVisible(custom)
        hints = {
            "email": "Each file comes out under 25 MB, ready to attach to an email.",
            "teams": "Good quality at 720p, great for Teams, OneNote and the website.",
            "smaller": "Keeps the resolution and roughly halves the file size.",
            "custom": "Each file comes out just under the size you choose.",
        }
        self.hint.setText(hints.get(self.preset.currentData(), ""))

    def current_options(self) -> dict:
        return {"preset": self.preset.currentData(), "size": self.size.value(),
                "maxh": self.maxh.currentData() or None}

    def process(self, job, progress, token):
        o = job.extra["opts"]
        out = mediaops.compress(job.path_obj, job.extra["out_dir"], o["preset"], o["size"], o["maxh"],
                                progress, token, name=job.name)
        import os
        before = os.path.getsize(job.path)
        after = os.path.getsize(out)
        if before:
            job.extra["note"] = f"{int(round(100 - after * 100 / before))}% smaller" if after < before else "already small"
        return [out]
