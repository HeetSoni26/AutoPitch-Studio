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
        result = PipelineResult()

        # ── Step 1: LLM structuring ──────────────────────────────────────
        self._status("llm_structuring")
        structured = self.llm.structure_prompt(project.input_prompt)
        slide_data   = structured["slide_data"]
        video_script = structured["video_script"]
        result.slide_data   = slide_data
        result.video_script = video_script

        # ── Step 2: Brand tokens ─────────────────────────────────────────
        self._status("brand_tokens")
        brand_tokens = self.styles.compile(project.brand_kit)

        # ── Step 3: SVG assets ───────────────────────────────────────────
        self._status("svg_assets")
        svg_assets = self.svg.generate(slide_data, brand_tokens)

        # ── Persist JSON artefacts ───────────────────────────────────────
        slide_json_url    = self.storage.put_json(project.id, "slide_data.json",   slide_data)
        video_script_url  = self.storage.put_json(project.id, "video_script.json", video_script)
        brand_tokens_url  = self.storage.put_json(project.id, "brand_tokens.json", brand_tokens)
        svg_manifest_url  = self.storage.put_json(project.id, "svg_manifest.json", svg_assets)

        # ── Step 4: PPTX deck (fastest value – mark deck_ready here) ────
        self._status("pptx_building")
        pptx_url = self.pptx.build_deck(project.id, slide_data, brand_tokens, svg_assets)

        result.assets.update({
            "json":  slide_json_url,
            "pptx":  pptx_url,
            "svg":   svg_manifest_url,
        })
        self._status("deck_ready")

        # ── Step 5: Scene video clips (ComfyUI / fallback) ───────────────
        self._status("video_rendering")
        scene_clips = self.comfyui.render_scenes(project.id, video_script, brand_tokens)

        # ── Step 6: TTS voiceover ────────────────────────────────────────
        self._status("audio_synthesis")
        voiceover_url = self.audio.synthesize(project.id, video_script)

        # ── Step 7: FFmpeg final MP4 ─────────────────────────────────────
        self._status("ffmpeg_compose")
        mp4_url = self.ffmpeg.compose(project.id, scene_clips, voiceover_url)

        result.assets.update({
            "mp4":   mp4_url,
            "audio": voiceover_url,
        })
        return result
