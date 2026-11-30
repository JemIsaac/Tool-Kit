"""Audio Cleanup: reduce noise and hum, boost speech, trim silence, even out loudness."""
from __future__ import annotations

from ... import mediaops
from ..helpmode import set_help
from ..jobtool import JobTool
from .common import check, column, combo, pair, row


class CleanupTool(JobTool):
    key = "cleanup"
    title = "Audio Cleanup"
    icon_name = "sparkle"
    accepts = ("audio", "video")
    verb = "Clean up"
    empty_title = "Drop recordings to clean up"
    empty_hint = ("Great for speeches, interviews and phone recordings: less background noise and hum, "
                  "clearer speech, and no dead air. Videos keep their picture.")

    def build_options(self):
        self.noise = combo([("off", "Off"), ("light", "Light"), ("strong", "Strong")], "cl_noise", "light", 110)
        set_help(self.noise, "Noise reduction", "Reduces steady background noise such as air-conditioning, "
                                                "fans and hiss. Strong can make voices sound a bit thin.")
        self.hum = check("Remove mains hum", "cl_hum", False, "Mains hum",
                         "Removes the 50 Hz electrical buzz you get from earth loops and long cable runs.")
        self.rumble = check("Cut low rumble", "cl_rumble", True, "Rumble",
                            "Filters out very low sounds like wind, foot noise and microphone handling.")
        self.speech = check("Boost quiet speech", "cl_speech", True, "Speech boost",
                            "Lifts quiet talkers and evens out people near and far from the microphone.")
        self.norm = check("Even out loudness", "cl_norm", True, "Loudness",
                          "Brings the whole file to a consistent, comfortable level.")
        self.trim = check("Trim silence at start && end", "cl_trim", True, "Trim silence",
                          "Removes dead air before the first and after the last sound (audio files only).")
        self.pauses = check("Shorten long pauses", "cl_pauses", False, "Shorten pauses",
                            "Cuts pauses longer than about a second down to half a second (audio files only).")
        self.fmt = combo([("same", "Same as original"), ("mp3", "MP3"), ("wav", "WAV")], "cl_fmt", "same", 160)
        set_help(self.fmt, "Save audio as", "Format for cleaned audio files. Videos are always saved as MP4.")
        return column(row(pair("Noise reduction", self.noise), self.hum, self.rumble, self.speech, self.norm),
                      row(self.trim, self.pauses, pair("Save audio as", self.fmt)))

    def current_options(self) -> dict:
        return {"noise": self.noise.currentData(), "hum": self.hum.isChecked(), "rumble": self.rumble.isChecked(),
                "speech": self.speech.isChecked(), "normalize": self.norm.isChecked(),
                "trim_silence": self.trim.isChecked(), "shorten_pauses": self.pauses.isChecked(),
                "fmt": self.fmt.currentData()}

    def process(self, job, progress, token):
        o = job.extra["opts"]
        return [mediaops.audio_cleanup(job.path_obj, job.extra["out_dir"], o, o["fmt"], progress, token,
                                       name=job.name)]
