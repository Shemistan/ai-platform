"""Подготовка медиа и сборка фильма. Склейка идёт по целым кадрам, звук — отдельно."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from aiplatform.core import media, runner, schema
from aiplatform.core.fsutil import atomic_write, atomic_write_json
from aiplatform.film import model
from aiplatform.montage.render import concat_list, srt
from aiplatform.studio import render as studio
from aiplatform.studio.cache import place
from aiplatform.video.timeline import FPS, PRESETS, ValidationError

SIZES = {"720p": (1280, 720), "1080p": (1920, 1080)}
MANIFEST_SCHEMA = 1


def dimensions(project: dict, resolution: str) -> tuple[int, int]:
    if resolution == "native":
        return PRESETS[project["preset"]][:2]
    if resolution not in SIZES:
        raise ValidationError("Выбери исходный размер кадра, 720p или 1080p.")
    size = SIZES[resolution]
    return size if project["aspect"] == "16:9" else size[::-1]


@dataclass(frozen=True)
class Renderer:
    ffmpeg: str
    cancel: threading.Event
    font: str = ""

    def run(self, args: list[str]) -> None:
        lines = []
        try:
            runner.run([self.ffmpeg, "-y", "-loglevel", "error", *args], lines.append, self.cancel, kind="render")
        except runner.RunFailed as exc:
            raise ValidationError(f"Не удалось обработать медиа: {exc} {' '.join(lines[-3:])}".strip()) from exc

    def image(self, source: Path, target: Path, size: tuple[int, int] | None = None) -> None:
        """Ракурс для правки должен быть PNG с размерами на сетке модели «Фото»."""
        if size is None and source.suffix == ".png":
            place(source, target)
            return
        args = ["-i", str(source), "-frames:v", "1"]
        if size:
            w, h = size
            args += ["-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"]
        self.run([*args, str(target)])

    def frame_at(self, source: Path, seconds: float, target: Path) -> None:
        self.run(["-ss", str(seconds), "-i", str(source), "-frames:v", "1", str(target)])
        if not target.is_file():
            raise ValidationError("Не удалось извлечь последний видимый кадр. Проверь длину предыдущего дубля.")

    def padded_line(self, source: Path, target: Path, duration: int) -> None:
        delay = round(model.LINE_OFFSET * 1000)
        length = duration + 1 / FPS + 0.05  # У LTX на один кадр больше, плюс запас на округление.
        self.run(
            ["-i", str(source), "-af", f"adelay={delay}:all=1,apad", "-t", str(length), "-ar", "48000", str(target)]
        )

    def prepare_take(self, source: Path, folder: Path) -> None:
        video = folder / "video.mp4"
        place(source, video)
        self.run(["-sseof", "-0.1", "-i", str(video), "-frames:v", "1", str(folder / "last.png")])
        self.run(["-i", str(video), "-vf", "scale=320:-2", "-frames:v", "1", "-q:v", "4", str(folder / "thumb.jpg")])
        if not all((folder / name).is_file() for name in ("last.png", "thumb.jpg")):
            raise ValidationError("Не удалось извлечь кадры дубля.")

    def _clip(self, work: Path, shot: dict, frames: int, filters: list[str]) -> Path:
        sid = shot["id"]
        if shot["active_take"]:
            take = model.find(shot["takes"], shot["active_take"], "Дубль")
            start = shot["trim_start_s"]
            if start + shot["duration_s"] > take["duration_s"] + 1e-6:
                raise ValidationError("Дубль короче шота с подрезкой. Уменьши подрезку или сделай новый дубль.")
            args = ["-ss", str(start), "-i", str(work / f"{sid}.mp4")]
        else:
            args = ["-loop", "1", "-framerate", str(FPS), "-i", str(work / f"{sid}.png")]
        out = work / f"clip-{sid}.mp4"
        self.run([
            *args, "-an", "-vf", ",".join(filters), "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movie_timescale", "24000", str(out),
        ])  # fmt: skip
        return out

    def _mix(self, work: Path, project: dict, cues: list[dict], duration: float) -> None:
        args = ["-f", "concat", "-safe", "0", "-i", str(work / "clips.txt")]
        graph = [f"anullsrc=r=48000:cl=stereo:d={duration}[silence]"]
        voices = "[silence]"
        for i, cue in enumerate(cues, 1):
            args += ["-i", str(work / f"{cue['id']}.mp3")]
            trim = f"atrim=start={cue['trim_s']},asetpts=PTS-STARTPTS," if cue["trim_s"] else ""
            graph.append(f"[{i}:a]aresample=48000,{trim}adelay={round(cue['s'] * 1000)}:all=1[v{i}]")
            voices += f"[v{i}]"
        graph.append(f"{voices}amix=inputs={len(cues) + 1}:duration=first:normalize=0[speech]")
        output = "speech"
        if project["music"]:
            args += ["-stream_loop", "-1", "-t", str(duration), "-i", str(work / project["music"])]
            graph.extend(
                [
                    f"[{len(cues) + 1}:a]aresample=48000,volume=0.35[music]",
                    "[speech]asplit[voice][key]",
                    "[music][key]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[bed]",
                    "[voice][bed]amix=inputs=2:duration=first:normalize=0[mix]",
                ]
            )
            output = "mix"
        # У полной тишины нет измеримой громкости: loudnorm может выдать нечисловые отсчёты.
        normalize = "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000," if cues or project["music"] else ""
        graph.append(f"[{output}]{normalize}asetpts=N/SR/TB,atrim=duration={duration}[audio]")
        self.run([
            *args, "-filter_complex", ";".join(graph), "-map", "0:v", "-map", "[audio]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", *studio.AI_METADATA,
            "-movflags", "+faststart+use_metadata_tags", str(work / "result" / "film.mp4"),
        ])  # fmt: skip

    def render(self, work: Path, project: dict, resolution: str = "native") -> None:
        if not project["shots"]:
            raise ValidationError("Добавь в фильм хотя бы один шот.")
        w, h = dimensions(project, resolution)
        filters = [
            f"fps={FPS}",
            f"scale={w}:{h}:flags=lanczos:force_original_aspect_ratio=increase",
            f"crop={w}:{h}",
            "setsar=1",
            "tpad=stop_mode=clone:stop=1",
        ]
        if project["ai_badge"]:
            if not media.has_filter(self.ffmpeg, "drawtext"):
                raise ValidationError(studio.FFMPEG_HINT)
            filters.extend(studio.badge_parts(studio.layout(f"{w}x{h}"), self.font))
        result = work / "result"
        result.mkdir()
        clips, cues, listing = [], [], []
        elapsed = 0.0
        cursor = 0
        for shot in project["shots"]:
            # Округляем границы, не длины: на сотне коротких шотов ошибка остаётся в пределах кадра.
            elapsed += shot["duration_s"]
            end = round(elapsed * FPS)
            clip = self._clip(work, shot, end - cursor, filters)
            listing.append(concat_list([clip]) + f"duration {(end - cursor) / FPS:.9f}\n")
            if shot["line"]:
                active = shot["active_take"]
                offset = model.LINE_OFFSET
                if active and model.speech_synced(shot, model.find(shot["takes"], active, "Дубль")):
                    offset -= shot["trim_start_s"]
                trim = max(0.0, -offset)
                if trim < shot["audio"]["duration_s"]:
                    cues.append(
                        {
                            "id": shot["id"],
                            "s": cursor / FPS + max(0.0, offset),
                            "e": cursor / FPS + offset + shot["audio"]["duration_s"],
                            "trim_s": trim,
                            "text": shot["line"]["text"],
                        }
                    )
            clips.append(
                {
                    "id": shot["id"],
                    "take": shot["active_take"],
                    "start_frame": cursor,
                    "end_frame": end,
                    "trim_start_s": shot["trim_start_s"],
                }
            )
            cursor = end
        atomic_write(work / "clips.txt", "".join(listing))
        self._mix(work, project, cues, cursor / FPS)
        atomic_write(result / "subtitles.srt", srt(cues))
        manifest = {
            "project_id": project["id"],
            "title": project["title"],
            "fps": FPS,
            "width": w,
            "height": h,
            "frames": cursor,
            "duration_s": cursor / FPS,
            "shots": clips,
            "lines": cues,
            "music": project["music"],
        }
        atomic_write_json(result / "manifest.json", schema.stamp(manifest, MANIFEST_SCHEMA))
