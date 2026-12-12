"""Préparation et lecture continue d'un aller-retour vidéo."""

import ctypes
from dataclasses import dataclass, replace
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import vlc


_SAMPLE_RATE = 48_000
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SOURCE_START_TAG = "picdj_source_start"


@dataclass(frozen=True)
class PingPongClip:
    path: Path
    start: float
    frame_rate: Fraction
    period: float
    has_audio: bool
    source_duration: float = 0.0


def pingpong_cache_path(cache_dir, source, start, stop):
    stat = source.stat()
    key = (str(source.resolve()), start, stop, stat.st_mtime_ns, stat.st_size)
    digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:32]
    return cache_dir / f"pp_v4_{digest}.mov"


def _probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         f"stream=codec_type,avg_frame_rate,r_frame_rate,duration_ts,time_base:format_tags={_SOURCE_START_TAG}",
         "-of", "json", str(path)],
        capture_output=True, check=True, creationflags=_NO_WINDOW,
    )
    return json.loads(result.stdout)


def _frame_rate(stream):
    for key in ("avg_frame_rate", "r_frame_rate"):
        value = stream.get(key, "0/0")
        if value not in ("0/0", "0/1"):
            return Fraction(value).limit_denominator(1001)
    return Fraction(25)


def _keyframe_interval(frame_rate):
    return max(1, int(frame_rate / 4))


def _stream_duration(stream):
    return int(stream["duration_ts"]) * Fraction(stream["time_base"])


def _read_clip(path):
    info = _probe(path)
    streams = info["streams"]
    start = float(info["format"]["tags"][_SOURCE_START_TAG])
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next((stream for stream in streams if stream["codec_type"] == "audio"), None)
    duration = _stream_duration(video)
    if duration <= 0:
        raise ValueError("Le cycle vidéo est vide.")
    period = max(duration, _stream_duration(audio)) if audio is not None else duration
    return PingPongClip(path, start, _frame_rate(video), float(period), audio is not None)


def _run_ffmpeg(*args, stdout=subprocess.DEVNULL):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)],
        stdout=stdout, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout


def _visible_frame_range(source_args, normalize):
    markers = _run_ffmpeg(
        *source_args, "-map", "0:v:0", "-vf",
        f"{normalize},blackdetect=d=0:pix_th=0.08:pic_th=0.98,metadata=mode=print:file=-:direct=1",
        "-f", "null", "-", stdout=subprocess.PIPE,
    )
    frame = first_visible = 0
    black_start = None
    for line in markers.splitlines():
        if line.startswith(b"frame:"):
            frame = int(line.removeprefix(b"frame:").split(maxsplit=1)[0])
        elif line.startswith(b"lavfi.black_start="):
            black_start = frame
        elif line.startswith(b"lavfi.black_end="):
            if black_start == 0:
                first_visible = frame
            black_start = None

    # Un segment entièrement noir doit conserver ses images.
    if black_start == 0:
        return 0, None
    return first_visible, black_start


def prefetch_clip(path, cache_path):
    """Limiter les rendus spéculatifs aux clips courts et aux disques non saturés."""
    video = next(s for s in _probe(path)["streams"] if s["codec_type"] == "video")
    duration = float(_stream_duration(video))
    if not cache_path.exists() and (duration > 10 or shutil.disk_usage(cache_path.parent).free < 2**30):
        return None
    clip = prepare_pingpong_clip(path, None, None, cache_path)
    return replace(clip, source_duration=duration)


def prepare_pingpong_clip(path, start, stop, cache_path):
    start = start or 0.0
    if cache_path.exists():
        try:
            return _read_clip(cache_path)
        except (ValueError, KeyError, StopIteration, subprocess.CalledProcessError):
            pass

    source_streams = _probe(path)["streams"]
    source_video = next(stream for stream in source_streams if stream["codec_type"] == "video")
    has_audio = any(stream["codec_type"] == "audio" for stream in source_streams)
    frame_rate = _frame_rate(source_video)
    source_args = []
    if start:
        source_args.extend(["-ss", f"{start:.6f}"])
    if stop is not None:
        source_args.extend(["-to", f"{stop:.6f}"])
    source_args.extend(["-i", str(path)])

    normalize = f"setpts=PTS-STARTPTS,fps={frame_rate}"
    first_frame, end_frame = _visible_frame_range(source_args, normalize)
    video_input = normalize
    if first_frame or end_frame is not None:
        video_input += f",trim=start_frame={first_frame}"
        if end_frame is not None:
            video_input += f":end_frame={end_frame}"
        video_input += ",setpts=PTS-STARTPTS"
    trim_start = first_frame / frame_rate
    clip_start = start + float(trim_start)
    metadata_args = ("-movflags", "+use_metadata_tags", "-metadata", f"{_SOURCE_START_TAG}={clip_start:.9f}")

    # À chaque extrémité, seule la branche aller conserve l'image charnière.
    video_filter = (
        f"[0:v:0]{video_input},split[fwd][to_rev];"
        "[to_rev]trim=start_frame=1,reverse,trim=start_frame=1,setpts=PTS-STARTPTS[rev];"
        f"[fwd][rev]concat=n=2:v=1:a=0,settb=expr=1/({frame_rate}),setpts=N[outv]"
    )
    with tempfile.TemporaryDirectory(dir=cache_path.parent) as directory:
        video_path = Path(directory) / "video.mov"
        _run_ffmpeg(
            *source_args, "-filter_complex", video_filter, "-map", "[outv]",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
            "-r", frame_rate, "-g", _keyframe_interval(frame_rate), "-sc_threshold", "0",
            *metadata_args, video_path,
        )

        rendered_path = video_path
        if has_audio:
            video = _probe(video_path)["streams"][0]
            samples = max(1, round(_stream_duration(video) * _SAMPLE_RATE / 2))
            first_sample = round(trim_start * _SAMPLE_RATE)
            end_sample = first_sample + samples
            # Les deux moitiés partagent leurs échantillons d'extrémité.
            # Le PCM évite les échantillons de délai et de remplissage du codec AAC.
            audio_filter = (
                f"[1:a:0]aresample={_SAMPLE_RATE}:async=1:first_pts=0,"
                f"apad=whole_len={end_sample},atrim=start_sample={first_sample}:end_sample={end_sample},"
                "asetpts=N/SR/TB,asplit[afwd][to_rev];"
                "[to_rev]areverse,asetpts=N/SR/TB[rev];"
                "[afwd][rev]concat=n=2:v=0:a=1,asetpts=N/SR/TB[outa]"
            )
            rendered_path = Path(directory) / "cycle.mov"
            _run_ffmpeg(
                "-i", video_path, *source_args, "-filter_complex", audio_filter,
                "-map", "0:v:0", "-map", "[outa]", "-c:v", "copy", "-c:a", "pcm_s16le",
                *metadata_args, rendered_path,
            )
        clip = _read_clip(rendered_path)
        try:
            rendered_path.replace(cache_path)
        except PermissionError:
            # Un autre lecteur Windows peut avoir ouvert le même cycle entre-temps.
            return _read_clip(cache_path)
    return replace(clip, path=cache_path)


class PingPongStream:
    """Présente plusieurs cycles comme une seule entrée LibVLC aux timestamps continus."""

    def __init__(self, instance, clip, source_time, paused):
        self.clip = clip
        # La reprise peut décoder immédiatement à partir de l'image clé précédente.
        relative_time = min(clip.period / 2, max(0.0, source_time - clip.start))
        interval = _keyframe_interval(clip.frame_rate)
        frame = int(relative_time * clip.frame_rate)
        phase = Fraction(frame - frame % interval) / clip.frame_rate
        phase_us = phase.numerator * 1_000_000 // phase.denominator
        self.phase = float(phase)

        command = [
            "ffmpeg", "-nostdin", "-v", "error", "-readrate", "1",
            "-readrate_initial_burst", f"{self.phase + 0.8:.6f}",
            "-stream_loop", "-1", "-i", str(clip.path),
            "-ss", f"{phase_us}us", "-map", "0:v:0", "-c:v", "copy",
        ]
        if clip.has_audio:
            command.extend(["-map", "0:a:0", "-af", "asetpts=N/SR/TB", "-c:a", "pcm_s16le"])
        command.extend(["-flush_packets", "1", "-f", "nut", "pipe:1"])
        self._process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, creationflags=_NO_WINDOW,
        )
        self.media = None
        try:
            callbacks = vlc.CallbackDecorators
            self._read_callback = callbacks.MediaReadCb(self._read)
            self.media = instance.media_new_callbacks(
                callbacks.MediaOpenCb(), self._read_callback,
                callbacks.MediaSeekCb(), callbacks.MediaCloseCb(), None,
            )
            if self.media is None:
                raise RuntimeError("LibVLC n'a pas ouvert le flux ping-pong.")
            self.media.add_option(":demux=avformat")
            self.media.add_option(":file-caching=300")
            self.media.add_option(":no-sub-autodetect-file")
            if paused:
                self.media.add_option(":start-paused")
        except Exception:
            self.terminate()
            self.close()
            raise

    def _read(self, _opaque, buffer, length):
        # LibVLC appelle cette méthode sur son thread de lecture.
        try:
            target = (ctypes.c_char * length).from_address(ctypes.addressof(buffer.contents))
            return self._process.stdout.readinto(target)
        except (OSError, ValueError):
            return -1

    def terminate(self):
        # Débloque _read avant l'arrêt synchrone de LibVLC.
        if self._process.poll() is None:
            self._process.kill()

    def close(self):
        self._process.stdout.close()
        self._process.wait()
        if self.media is not None:
            self.media.release()
            self.media = None
        self._read_callback = None
