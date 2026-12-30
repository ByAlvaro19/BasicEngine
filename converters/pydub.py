# Stand-in for pydub in the browser (there is no FFmpeg there). songs.py still decides which
# files make up each output; "export" just records them, and port.js mixes and encodes the MP3.
import json


class AudioSegment:
    def __init__(self, inputs=()):
        self.inputs = list(inputs)

    @classmethod
    def from_file(cls, path):
        return cls([path])

    @classmethod
    def silent(cls, duration=0):
        return cls()

    def __len__(self):
        return 0

    def __add__(self, other):
        return AudioSegment(self.inputs + other.inputs)

    def overlay(self, other, position=0):
        return self + other

    def export(self, path, format=None, bitrate=None):
        with open(path, "w") as f:
            json.dump(self.inputs, f)
