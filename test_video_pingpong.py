from array import array
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from video_pingpong import pingpong_cache_path, prepare_pingpong_clip


def ffmpeg(*args):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)],
        capture_output=True, check=True,
    )
    return result.stdout


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg est requis")
class PingPongTest(unittest.TestCase):
    def test_black_padding_at_ends_preserves_interior_and_audio_alignment(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / "source.mov"
            ffmpeg(
                "-f", "lavfi", "-i", "color=black:s=32x32:r=25:d=0.36",
                "-f", "lavfi", "-i", "aevalsrc=0.15+0.1*t:s=48000:d=0.36",
                "-vf", "geq=lum='if(between(N,2,6)*not(eq(N,4)),64+10*N,16)':cb=128:cr=128",
                "-c:v", "libx264", "-crf", "0", "-c:a", "pcm_s16le", source,
            )
            cache = pingpong_cache_path(directory, source, None, None)
            clip = prepare_pingpong_clip(source, None, None, cache)
            self.assertAlmostEqual(clip.start, 2 / 25)
            self.assertEqual(prepare_pingpong_clip(source, None, None, cache), clip)

            pixels = ffmpeg("-i", cache, "-map", "0:v:0", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1")
            luminance = pixels[::32 * 32 * 3 // 2]
            expected = [84, 94, 16, 114, 124, 114, 16, 94]
            self.assertEqual(len(luminance), len(expected))
            for actual, value in zip(luminance, expected):
                self.assertAlmostEqual(actual, value, delta=2)

            source_audio = array("h", ffmpeg("-i", source, "-map", "0:a:0", "-f", "s16le", "pipe:1"))
            rendered_audio = array("h", ffmpeg("-i", cache, "-map", "0:a:0", "-f", "s16le", "pipe:1"))
            forward = source_audio[2 * 48_000 // 25:6 * 48_000 // 25]
            self.assertEqual(rendered_audio, forward + forward[::-1])


class NeighborTest(unittest.TestCase):
    def setUp(self):
        from event_handler import EventHandler
        from liste import Liste

        self.handler = EventHandler.__new__(EventHandler)
        self.handler.active_loop_key = None
        self.handler.loop_bindings = {}
        self.liste = self.handler.liste = Liste()
        self.paths = self.liste.image_list = [Path(f"{i}.mp4") for i in range(8)]
        self.liste.current_index = 0

    def test_manual_neighbors_wrap_and_skip_images(self):
        self.paths[2] = Path("image.jpg")
        self.assertEqual(self.handler.pingpong_neighbors(),
                         [self.paths[i] for i in (1, 7, 6, 3, 4)])

    def test_random_preserves_draw_and_previous(self):
        self.liste.random_play = True
        self.liste.previous_index = 5
        self.handler._random_lookahead = [3, 2, 6, 1]
        self.assertEqual(self.handler.pingpong_neighbors(),
                         [self.paths[i] for i in (3, 5, 2, 6, 1)])
        self.assertEqual(self.handler._random_lookahead, [3, 2, 6, 1])
        self.assertEqual(self.liste.previous_index, 5)

    def test_file_loop_skips_video_prefetch(self):
        self.handler.active_loop_key = 1
        self.handler.loop_bindings[1] = {"type": "video_range", "indices": [0, 1]}
        self.assertEqual(self.handler.pingpong_neighbors(), [])
