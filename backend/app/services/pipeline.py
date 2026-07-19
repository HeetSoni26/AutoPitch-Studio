"""
AutoPitch Studio – generation pipeline.

Coordinates all steps in order, updating project status at each milestone
so the frontend can show progress in real time.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .adapters import (
    AudioService,
    ComfyUIClient,
    FFmpegComposer,
    LLMStructurer,
    PptxServiceClient,
    StorageClient,
    StyleDictionaryCompiler,
    SvgAssetGenerator,
)


@dataclass
class PipelineResult:
    assets: dict[str, str] = field(default_factory=dict)
    slide_data: dict = field(default_factory=dict)
    video_script: dict = field(default_factory=dict)


class GenerationPipeline:
    """Coordinates all AutoPitch generation steps."""

    def __init__(self, on_status=None) -> None:
        self.llm     = LLMStructurer()
        self.styles  = StyleDictionaryCompiler()
        self.svg     = SvgAssetGenerator()
        self.pptx    = PptxServiceClient()
        self.comfyui = ComfyUIClient()
        self.audio   = AudioService()
        self.ffmpeg  = FFmpegComposer()
        self.storage = StorageClient()
        self._on_status = on_status  # callable(status_str) for progress updates

    def _status(self, s: str) -> None:
        if self._on_status:
            try:
                self._on_status(s)
            except Exception:
                pass

    def run(self, project) -> PipelineResult:
        import sys, traceback as _tb
        def _trace(msg):
            print(f"[PIPELINE] {msg}", flush=True)
            sys.stdout.flush()

        result = PipelineResult()

        # ── Step 1: LLM structuring ──────────────────────────────────────
        _trace("Step 1/7: LLM structuring — START")
        self._status("llm_structuring")
        structured = self.llm.structure_prompt(project.input_prompt)
        slide_data   = structured["slide_data"]
        video_script = structured["video_script"]
        result.slide_data   = slide_data
        result.video_script = video_script
        _trace(f"Step 1/7: LLM structuring — DONE  ({len(slide_data.get('slides',[]))} slides)")

        # ── Step 2: Brand tokens ─────────────────────────────────────────
        _trace("Step 2/7: Brand tokens — START")
        self._status("brand_tokens")
        brand_tokens = self.styles.compile(project.brand_kit)
        _trace("Step 2/7: Brand tokens — DONE")

        # ── Step 3: SVG assets ───────────────────────────────────────────
        _trace("Step 3/7: SVG assets — START")
        self._status("svg_assets")
        svg_assets = self.svg.generate(slide_data, brand_tokens)
        _trace(f"Step 3/7: SVG assets — DONE  ({len(svg_assets)} assets)")

        # ── Persist JSON artefacts ───────────────────────────────────────
        _trace("Persisting JSON artefacts…")
        slide_json_url    = self.storage.put_json(project.id, "slide_data.json",   slide_data)
        video_script_url  = self.storage.put_json(project.id, "video_script.json", video_script)
        brand_tokens_url  = self.storage.put_json(project.id, "brand_tokens.json", brand_tokens)
        svg_manifest_url  = self.storage.put_svg_zip(project.id, "svg_assets.zip", svg_assets)
        _trace("Persisting JSON artefacts — DONE")

        # ── Step 4: PPTX deck (fastest value – mark deck_ready here) ────
        _trace("Step 4/7: PPTX build — START")
        self._status("pptx_building")
        try:
            pptx_url = self.pptx.build_deck(project.id, slide_data, brand_tokens, svg_assets)
            _trace(f"Step 4/7: PPTX build — DONE  url={pptx_url}")
        except Exception as exc:
            _trace(f"Step 4/7: PPTX build — FAILED: {exc}")
            _tb.print_exc()
            raise

        result.assets.update({
            "json":  slide_json_url,
            "pptx":  pptx_url,
            "svg":   svg_manifest_url,
        })
        self._status("deck_ready")

        # ── Step 5: Scene video clips (ComfyUI / fallback) ───────────────
        _trace("Step 5/7: Video rendering — START")
        self._status("video_rendering")
        try:
            scene_clips = self.comfyui.render_scenes(project.id, video_script, brand_tokens)
            _trace(f"Step 5/7: Video rendering — DONE  ({len(scene_clips)} clips)")
        except Exception as exc:
            _trace(f"Step 5/7: Video rendering — FAILED: {exc}")
            _tb.print_exc()
            raise

        # ── Step 6: TTS voiceover ────────────────────────────────────────
        _trace("Step 6/7: Audio synthesis — START")
        self._status("audio_synthesis")
        try:
            voiceover_url = self.audio.synthesize(project.id, video_script)
            _trace(f"Step 6/7: Audio synthesis — DONE  url={voiceover_url}")
        except Exception as exc:
            _trace(f"Step 6/7: Audio synthesis — FAILED: {exc}")
            _tb.print_exc()
            raise

        # ── Step 7: FFmpeg final MP4 ─────────────────────────────────────
        _trace("Step 7/7: FFmpeg compose — START")
        self._status("ffmpeg_compose")
        try:
            mp4_url = self.ffmpeg.compose(project.id, scene_clips, voiceover_url)
            _trace(f"Step 7/7: FFmpeg compose — DONE  url={mp4_url}")
        except Exception as exc:
            _trace(f"Step 7/7: FFmpeg compose — FAILED: {exc}")
            _tb.print_exc()
            raise

        result.assets.update({
            "mp4":   mp4_url,
            "audio": voiceover_url,
        })
        _trace("Pipeline COMPLETE ✓")
        return result
