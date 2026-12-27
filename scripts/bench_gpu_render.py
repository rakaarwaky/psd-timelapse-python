"""Benchmark native GPU rendering to MP4 outside the scheduled CPU perf gate.

Run from the checkout with:
    uv run python -m scripts.bench_gpu_render --expect-codec h264_vaapi \
        --report gpu-baseline.json

Repeat with the same options on the candidate revision for an A/B comparison.
Each run uses a fresh pipeline and encoder. Warmups prime OS and driver caches
and are excluded from the report. Videos are encoded under the app's XDG data
directory and removed after measurement. The synthetic scene bypasses PSD
preparation and uses the same GPU renderer, shutter selection and MP4 encoder.

Stage times are host wall times. GL completion wait measures the application's
existing glFinish calls. Readback measures the pixel transfer and any wait in
that call, including pixel packing on the ordinary raster path. Layer upload
counts and bytes reflect source texel transfers, excluding framebuffer
allocations. These stages are included in rasterization wall time. Pipe time
measures writing and draining a raw frame to FFmpeg, whose encoder runs concurrently.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import ModuleType
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

if TYPE_CHECKING:
    from modules.compositor.src.taxonomy_compositor_scene_vo import (
        SceneFrame,
        SceneLayer,
    )


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sycan-front-shirt.psd"
SYNTHETIC_LAYERS = 16
H264_ENCODERS = frozenset(
    {"h264_amf", "h264_nvenc", "h264_vaapi", "libopenh264", "libx264"}
)


def _sample_stats(samples: list[float]) -> dict[str, float | int | None]:
    if not samples:
        return {"count": 0, "median_ms": None, "p95_ms": None, "total_ms": 0.0}
    ranked = sorted(samples)
    return {
        "count": len(samples),
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(ranked[math.ceil(len(ranked) * 0.95) - 1], 3),
        "total_ms": round(sum(samples), 3),
    }


@dataclass
class RenderProfile:
    stages: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    shutter_groups: Counter[int] = field(default_factory=Counter)
    gl_renderer: str | None = None
    texture_upload_bytes: int = 0
    _frame_started: float = 0.0

    def wrap(
        self, stack: ExitStack, owner: type | ModuleType, name: str, stage: str
    ) -> None:
        original = getattr(owner, name)

        @wraps(original)
        def measured(*args: Any, **kwargs: Any) -> Any:
            started = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                self.stages[stage].append((perf_counter() - started) * 1000)

        stack.enter_context(patch.object(owner, name, measured))

    @contextmanager
    def capture(self) -> Iterator[None]:
        from modules.compositor.src.capabilities_compositor_runner import (
            CompositorCapability,
        )
        from modules.renderer.src import (
            capabilities_renderer_runner as runner,
        )
        from modules.renderer.src import (
            taxonomy_renderer_fbo_accum_vo as accumulation,
        )
        from modules.renderer.src import (
            taxonomy_renderer_fbo_vo as fbo,
        )
        from modules.renderer.src import (
            utility_gpu_rasterizer as gpu,
        )
        from modules.renderer.src.capabilities_frame_rasterizer import (
            CapabilitiesFrameRasterizer,
        )
        from modules.renderer.src.capabilities_video_encoder import (
            CapabilitiesVideoEncoder,
        )

        bind_pipeline = gpu._bind_pipeline_current
        stream_frames = runner.RendererCapability._stream_frames
        sample_shutter = runner.centered_shutter_samples
        write_frame = CapabilitiesVideoEncoder._write_frame_bytes
        upload = gpu.glTexImage2D

        def bind_and_identify() -> bool:
            bound = bind_pipeline()
            if bound and self.gl_renderer is None:
                from OpenGL.GL import GL_RENDERER, glGetString

                value = glGetString(GL_RENDERER)
                if value:
                    self.gl_renderer = value.decode(errors="replace")
            return bound

        def begin_stream(*args: Any, **kwargs: Any) -> int:
            self._frame_started = perf_counter()
            return stream_frames(*args, **kwargs)

        def count_shutter(*args: Any, **kwargs: Any) -> Any:
            samples, weights = sample_shutter(*args, **kwargs)
            self.shutter_groups[len(samples)] += 1
            return samples, weights

        def record_pipe(encoder: Any, frame: bytes) -> None:
            started = perf_counter()
            write_frame(encoder, frame)
            finished = perf_counter()
            self.stages["ffmpeg_pipe"].append((finished - started) * 1000)
            self.stages["frame_interval"].append(
                (finished - self._frame_started) * 1000
            )
            self._frame_started = finished

        def record_upload(*args: Any) -> None:
            pixels = args[-1]
            started = perf_counter()
            upload(*args)
            if isinstance(pixels, bytes):
                self.stages["layer_upload"].append((perf_counter() - started) * 1000)
                self.texture_upload_bytes += len(pixels)

        with ExitStack() as stack:
            self.wrap(stack, CompositorCapability, "prepare_scene", "scene_preparation")
            self.wrap(stack, CompositorCapability, "_build_scene_frame", "scene_frame")
            self.wrap(
                stack, CapabilitiesVideoEncoder, "start_recording", "ffmpeg_start"
            )
            self.wrap(stack, CapabilitiesVideoEncoder, "save", "ffmpeg_finalize")
            for name in (
                "rasterize_batch_np",
                "rasterize_batch_accumulated",
                "rasterize_interp",
            ):
                self.wrap(stack, CapabilitiesFrameRasterizer, name, "rasterize")
            for module in (gpu, accumulation, fbo):
                self.wrap(stack, module, "glFinish", "gl_completion_wait")
            self.wrap(stack, gpu, "_bind_layer_texture", "layer_texture_bind")
            self.wrap(stack, gpu, "_read_frame_to_numpy", "gl_readback")
            for module in (accumulation, fbo):
                self.wrap(stack, module, "glReadPixels", "gl_readback")
            stack.enter_context(patch.object(gpu, "glTexImage2D", record_upload))
            stack.enter_context(
                patch.object(gpu, "_bind_pipeline_current", bind_and_identify)
            )
            stack.enter_context(
                patch.object(runner.RendererCapability, "_stream_frames", begin_stream)
            )
            stack.enter_context(
                patch.object(runner, "centered_shutter_samples", count_shutter)
            )
            stack.enter_context(
                patch.object(
                    CapabilitiesVideoEncoder, "_write_frame_bytes", record_pipe
                )
            )
            yield


def _synthetic_frames(count: int) -> tuple[SceneFrame, ...]:
    from PIL import Image, ImageDraw

    from modules.compositor.src.taxonomy_compositor_scene_vo import (
        CameraState,
        SceneFrame,
        SceneLayer,
        SceneLayerKind,
        SceneTransform,
        Vector3,
    )

    layers = []
    for index in range(SYNTHETIC_LAYERS):
        color = ((37 * index) % 256, (89 * index) % 256, (151 * index) % 256)
        image = Image.new("RGBA", (384, 384), (*color, 220))
        draw = ImageDraw.Draw(image)
        for offset in range(0, 384, 24):
            draw.line(
                (offset, 0, 383 - offset, 383), fill=(255, 255, 255, 255), width=5
            )
        layers.append(
            SceneLayer(
                layer_id=f"layer-{index}",
                name=f"Layer {index}",
                kind=SceneLayerKind.DESIGN,
                texture_path="",
                transform=SceneTransform(
                    position=Vector3(
                        (index % 4 - 1.5) * 160,
                        (index // 4 - 1.5) * 260,
                        float(index),
                    )
                ),
                image_data=image,
            )
        )

    def animate(index: int, layer: SceneLayer, frame: int) -> SceneLayer:
        position = layer.transform.position
        return replace(
            layer,
            opacity=0.88 - (frame / (count - 1)) * 0.50 if index % 4 else 1.0,
            transform=replace(
                layer.transform,
                position=replace(
                    position,
                    x=position.x + (frame - count // 2) * 4.0
                    if index % 3 == 0
                    else position.x,
                ),
            ),
        )

    return tuple(
        SceneFrame(
            layers=tuple(
                animate(index, layer, frame) for index, layer in enumerate(layers)
            ),
            camera=CameraState.canonical(),
            output_size=(1080, 1920),
            frame_index=frame,
        )
        for frame in range(count)
    )


def _measure(
    workload: str,
    psd: Path,
    synthetic: tuple[SceneFrame, ...],
    directory: Path,
    expected_codec: str | None,
) -> dict[str, Any]:
    from modules.compositor.src.root_compositor_container import CompositorContainer
    from modules.renderer.src.root_renderer_container import RendererContainer
    from modules.shared.src.taxonomy_common_vo import FilePath, Uuid
    from modules.shared.src.taxonomy_path_vo import PsdFilePathVO
    from modules.shared.src.taxonomy_pipeline_state_vo import PsdToMp4Config
    from modules.system.src.capabilities_system_pipeline import (
        CapabilitiesSystemPipeline,
    )
    from modules.system.src.taxonomy_system_vo import RenderRequestVO

    profile = RenderProfile()
    output = directory / f"{workload}.mp4"
    config = PsdToMp4Config()
    with profile.capture():
        started = perf_counter()
        renderer = RendererContainer(raster_backend="gpu")
        try:
            if workload == "psd":
                compositor = CompositorContainer(config=config)
                pipeline = CapabilitiesSystemPipeline(
                    compositor.orchestrator, renderer.orchestrator, render_config=config
                )
                result = pipeline.render(
                    Uuid(),
                    RenderRequestVO(
                        input_path=PsdFilePathVO(str(psd)),
                        output_path=FilePath(str(output)),
                        workspace_path=FilePath(str(directory)),
                    ),
                    lambda _: None,
                )
                frames = result.total_frames.value
            else:
                result = renderer.orchestrator.render_video(
                    iter(synthetic), len(synthetic), 30.0, output, config
                )
                frames = result.total_frames
            elapsed = perf_counter() - started
        finally:
            renderer.render_context.release_session()

    progress = renderer.video_encoder.get_progress()
    codec = progress["codec"]
    if codec not in H264_ENCODERS or (
        expected_codec is not None and codec != expected_codec
    ):
        raise RuntimeError(
            f"Expected {expected_codec or 'an H.264 encoder'}, got {codec}"
        )
    if not profile.gl_renderer or any(
        name in profile.gl_renderer.lower()
        for name in ("llvmpipe", "softpipe", "swrast", "software rasterizer")
    ):
        raise RuntimeError(f"Expected hardware OpenGL, got {profile.gl_renderer!r}")
    if len(profile.stages["frame_interval"]) != frames or not output.stat().st_size:
        raise RuntimeError(f"Benchmark did not observe all {frames} encoded frames")
    if workload == "synthetic" and not any(
        samples > 1 for samples in profile.shutter_groups
    ):
        raise RuntimeError("Synthetic workload did not exercise GPU motion blur")
    return {
        "workload": workload,
        "gl_renderer": profile.gl_renderer,
        "encoder": codec,
        "size": progress["size"],
        "output_fps": progress["fps"],
        "frames": frames,
        "wall_seconds": round(elapsed, 6),
        "render_fps": round(frames / elapsed, 3),
        "texture_upload_bytes": profile.texture_upload_bytes,
        "shutter_groups": dict(sorted(profile.shutter_groups.items())),
        "stages": {
            stage: _sample_stats(times) for stage, times in profile.stages.items()
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--workload", choices=("both", "psd", "synthetic"), default="both"
    )
    parser.add_argument(
        "--psd", type=Path, default=FIXTURE, help="PSD for the end-to-end workload"
    )
    parser.add_argument(
        "--frames", type=int, default=48, help="Synthetic frame count (default 48)"
    )
    parser.add_argument(
        "--runs", type=int, default=3, help="Measured runs per workload (default 3)"
    )
    parser.add_argument(
        "--warmup", type=int, default=1, help="Warmups per workload (default 1)"
    )
    parser.add_argument(
        "--expect-codec",
        choices=sorted(H264_ENCODERS),
        help="Require this FFmpeg encoder",
    )
    parser.add_argument("--report", type=Path, help="Write a JSON report to this path")
    args = parser.parse_args(argv)
    if args.runs < 1 or args.warmup < 0 or args.frames < 3:
        parser.error("Use at least 1 run, 0 warmups and 3 synthetic frames")
    workloads = ("psd", "synthetic") if args.workload == "both" else (args.workload,)
    if "psd" in workloads and not args.psd.is_file():
        parser.error(f"PSD file does not exist: {args.psd}")

    from modules.shared.src.taxonomy_xdg_paths_vo import XDGPaths

    data = XDGPaths.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    results = {}
    synthetic = _synthetic_frames(args.frames) if "synthetic" in workloads else ()
    for workload in workloads:
        runs = []
        for index in range(args.warmup + args.runs):
            phase = (
                f"warmup {index + 1}/{args.warmup}"
                if index < args.warmup
                else f"run {index - args.warmup + 1}/{args.runs}"
            )
            print(f"{workload}: {phase}", file=sys.stderr, flush=True)
            with TemporaryDirectory(prefix="gpu-benchmark-", dir=data) as directory:
                run = _measure(
                    workload,
                    args.psd.resolve(),
                    synthetic,
                    Path(directory),
                    args.expect_codec,
                )
            if index >= args.warmup:
                runs.append(run)
        wall_times = [run["wall_seconds"] for run in runs]
        results[workload] = {
            "wall_median_seconds": statistics.median(wall_times),
            "runs": runs,
        }

    report = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "psd": str(args.psd.resolve()) if "psd" in workloads else None,
        "synthetic_frames": len(synthetic),
        "synthetic_layers": SYNTHETIC_LAYERS if synthetic else 0,
        "warmups": args.warmup,
        "results": results,
    }
    rendered = json.dumps(report, indent=2)
    if args.report is not None:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
