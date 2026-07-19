"""
AutoPitch Studio – pipeline adapter implementations (100% free / open-source)

LLM       : Ollama (local)  →  Groq free API  →  built-in stub
STT       : OpenAI Whisper  (local, CPU-friendly base model)
TTS       : pyttsx3 (OS voices, zero install)  →  Coqui TTS if available
Video     : FFmpeg python wrapper
Images    : ComfyUI REST API (local GPU)  →  placeholder frame fallback
Storage   : local filesystem  →  S3 if credentials are set
PPTX      : Node PptxGenJS microservice
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from ..config import get_settings

log = logging.getLogger("autopitch.adapters")
settings = get_settings()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ARTIFACT_ROOT = Path(settings.storage_root).resolve()
ARTIFACT_ROOT.mkdir(parents=True, exist_ok=True)


def _project_dir(project_id: str) -> Path:
    d = ARTIFACT_ROOT / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _local_url(project_id: str, filename: str) -> str:
    return f"{settings.storage_base_url}/{project_id}/{filename}"


# ---------------------------------------------------------------------------
# LLM Structurer  (Ollama → Groq → stub)
# ---------------------------------------------------------------------------

SLIDE_SCHEMA_PROMPT = """
You are a world-class pitch-deck consultant who creates investor-ready presentations.
Given a product brief, output ONLY valid JSON with the following structure and no extra text.

LAYOUT TYPES (choose the best fit for each slide):
- "title_hero"       → Slide 1 only. Large centered title + tagline. No bullets.
- "content_image"    → Text on the left, image placeholder on the right. Good for product/solution slides.
- "two_column"       → Two columns of content side by side. Good for comparisons, before/after.
- "stats_bar"        → 3-4 large metric callout boxes. Good for traction, market size, financials.
- "table"            → Full-width data table. Good for pricing, competitive analysis, feature comparison.
- "timeline"         → Horizontal milestone timeline. Good for roadmap, company history.
- "quote_highlight"  → Large pull-quote with attribution. Good for testimonials, mission statements.
- "closing_cta"      → Final slide with call-to-action and contact info.

IMPORTANT RULES:
- Generate exactly 10 slides.
- Each bullet must be a COMPLETE, DETAILED sentence (not a fragment).
- Write 4-6 bullets per slide (not 3).
- Intro should be 1-2 full sentences that set context for the slide.
- Speaker notes should be 3-5 sentences with deeper talking points.
- The highlights array should contain 2-4 metric/callout items for stats_bar and relevant slides.
- The image_query should be a specific, descriptive stock photo search term.

{
  "slide_data": {
    "slides": [
      {
        "slide_number": 1,
        "layout": "title_hero | content_image | two_column | stats_bar | table | timeline | quote_highlight | closing_cta",
        "title": "string",
        "intro": "string (1-2 sentence opening paragraph for the slide)",
        "bullets": ["string (complete sentence)", "string", "string", "string"],
        "highlights": [
          {"label": "string (metric name)", "value": "string (e.g. $2.4M or 340%)"}
        ],
        "image_query": "string (stock photo search query, e.g. 'team collaborating in modern office')",
        "table": {
          "headers": ["Column 1", "Column 2", "Column 3"],
          "rows": [["cell", "cell", "cell"]]
        },
        "timeline": [
          {"year": "2024", "event": "string"}
        ],
        "chart_data": {
          "chart_type": "bar | line | donut",
          "labels": ["Q1", "Q2", "Q3", "Q4"],
          "values": [10, 25, 40, 65]
        },
        "speaker_notes": "string (3-5 detailed sentences for the presenter)"
      }
    ]
  },
  "video_script": {
    "duration_seconds": 60,
    "scenes": [
      {
        "scene_number": 1,
        "duration_seconds": 5,
        "description": "string (visual scene description for image generation)",
        "voiceover": "string"
      }
    ]
  }
}

SLIDE SEQUENCE GUIDE (suggested layouts):
1. Executive Summary → title_hero
2. The Problem → content_image
3. Our Solution → content_image
4. Product Demo / How It Works → two_column
5. Market Opportunity → stats_bar
6. Go-to-Market Strategy → timeline or two_column
7. Traction & Proof Points → stats_bar
8. Unit Economics / Business Model → table or stats_bar
9. The Team → content_image or two_column
10. Investment Ask / Next Steps → closing_cta

Include only the fields that are relevant to each slide's layout. Omit empty arrays or null fields.
For title_hero: use only title, intro, image_query, speaker_notes.
For stats_bar: use title, intro, highlights (3-4 items), speaker_notes.
For table: use title, intro, table, speaker_notes.
For timeline: use title, intro, timeline (4-6 milestones), speaker_notes.
For closing_cta: use title, intro, highlights (2-3 key asks), speaker_notes.
"""


class LLMStructurer:
    """Tries Ollama first (local, free), then Groq free tier, then stub."""

    def structure_prompt(self, prompt: str) -> dict[str, Any]:
        result = self._try_ollama(prompt) or self._try_groq(prompt)
        if result:
            return result
        log.warning("LLM unavailable – using built-in stub content")
        return self._stub(prompt)

    # ── Ollama ──────────────────────────────────────────────────────────────
    def _try_ollama(self, prompt: str) -> dict[str, Any] | None:
        if settings.llm_provider not in ("ollama", "auto"):
            return None
        try:
            import ollama  # type: ignore
            resp = ollama.chat(
                model=settings.ollama_model,
                messages=[
                    {"role": "system", "content": SLIDE_SCHEMA_PROMPT},
                    {"role": "user", "content": f"Product brief: {prompt}"},
                ],
                format="json",
                options={"temperature": 0.7},
            )
            raw = resp["message"]["content"]
            return self._parse_json(raw)
        except Exception as exc:
            log.info("Ollama unavailable: %s", exc)
            return None

    # ── Groq free tier ──────────────────────────────────────────────────────
    def _try_groq(self, prompt: str) -> dict[str, Any] | None:
        if not settings.groq_api_key:
            return None
        try:
            from groq import Groq  # type: ignore
            client = Groq(api_key=settings.groq_api_key)
            resp = client.chat.completions.create(
                model=settings.groq_model,
                messages=[
                    {"role": "system", "content": SLIDE_SCHEMA_PROMPT},
                    {"role": "user", "content": f"Product brief: {prompt}"},
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
            )
            raw = resp.choices[0].message.content
            return self._parse_json(raw)
        except Exception as exc:
            log.info("Groq unavailable: %s", exc)
            return None

    def _parse_json(self, raw: str) -> dict[str, Any] | None:
        try:
            data = json.loads(raw)
            # Validate minimal structure
            if "slide_data" in data and "video_script" in data:
                return data
            log.warning("LLM JSON missing required keys")
        except json.JSONDecodeError as exc:
            log.warning("LLM returned invalid JSON: %s", exc)
        return None

    def _stub(self, prompt: str) -> dict[str, Any]:
        topic = prompt.strip().rstrip(".")[:60]
        slides = [
            {
                "slide_number": 1,
                "layout": "title_hero",
                "title": topic or "Transforming the Future",
                "intro": f"An investor-ready overview of {topic}. We are building the definitive solution in this space.",
                "image_query": "modern startup office with team celebrating success",
                "speaker_notes": f"Welcome everyone. Today I will walk you through {topic}. We have an extraordinary opportunity ahead of us. This deck covers the problem, our solution, market size, traction, and our investment ask. Let's dive in.",
            },
            {
                "slide_number": 2,
                "layout": "content_image",
                "title": "The Problem",
                "intro": "The market is plagued by inefficiency, high costs, and outdated workflows that cost businesses billions every year.",
                "bullets": [
                    "Current solutions require extensive manual effort, leading to 40% productivity loss across the industry.",
                    "Legacy systems are fragmented and siloed, making data-driven decisions nearly impossible for growing teams.",
                    "Customer satisfaction scores have declined 25% year-over-year due to slow response times and poor tooling.",
                    "Compliance and regulatory requirements add layers of complexity that existing tools simply cannot handle.",
                    "The total addressable cost of this problem exceeds $50 billion annually across North America alone.",
                ],
                "image_query": "frustrated business professional looking at complex spreadsheets on computer",
                "speaker_notes": "Let me paint a picture of the status quo. Businesses today are stuck with tools that were designed a decade ago. The result is wasted time, frustrated teams, and missed revenue. Every company we've spoken to confirms these pain points.",
            },
            {
                "slide_number": 3,
                "layout": "content_image",
                "title": "Our Solution",
                "intro": f"{topic} eliminates these pain points with an intelligent, unified platform built for modern teams.",
                "bullets": [
                    "AI-powered automation reduces manual work by 70%, freeing teams to focus on strategic priorities.",
                    "Real-time analytics dashboard provides actionable insights with zero configuration required.",
                    "Seamless integrations with 50+ existing tools ensure adoption without disrupting current workflows.",
                    "Enterprise-grade security with SOC 2 compliance, end-to-end encryption, and role-based access controls.",
                    "Self-serve onboarding means customers see value within their first 15 minutes, not their first 15 days.",
                ],
                "image_query": "clean modern SaaS dashboard interface on laptop screen with charts",
                "speaker_notes": "Our platform is purpose-built to solve every problem we just discussed. The key differentiator is our AI engine that learns from each customer's data to deliver personalised automation. We have designed for simplicity — customers go live in under an hour.",
            },
            {
                "slide_number": 4,
                "layout": "two_column",
                "title": "How It Works",
                "intro": "A simple three-step workflow that transforms complexity into clarity.",
                "bullets": [
                    "Step 1 — Connect: Integrate your existing data sources with one-click connectors for Salesforce, HubSpot, Slack, and more.",
                    "Step 2 — Automate: Our AI engine analyses your workflows and suggests optimisations that save 15+ hours per week.",
                    "Step 3 — Scale: As your team grows, the platform adapts automatically — no reconfiguration needed.",
                    "Built-in templates accelerate time-to-value for common industry workflows across SaaS, e-commerce, and fintech.",
                ],
                "image_query": "workflow automation diagram with connected nodes and data flow",
                "speaker_notes": "The beauty of our approach is simplicity. In three steps, teams go from fragmented to fully automated. The AI continuously improves its recommendations based on usage patterns. Our customers consistently report that the platform pays for itself within the first month.",
            },
            {
                "slide_number": 5,
                "layout": "stats_bar",
                "title": "Market Opportunity",
                "intro": "We are targeting a massive and rapidly growing market with strong secular tailwinds.",
                "highlights": [
                    {"label": "TAM", "value": "$84B"},
                    {"label": "SAM", "value": "$12B"},
                    {"label": "SOM (Year 3)", "value": "$240M"},
                    {"label": "CAGR", "value": "34%"},
                ],
                "bullets": [
                    "The global market for intelligent automation is projected to reach $84 billion by 2028.",
                    "Our initial beachhead — mid-market SaaS companies with 50-500 employees — represents a $12 billion segment.",
                    "Strong regulatory tailwinds in data privacy and compliance are accelerating enterprise adoption.",
                ],
                "speaker_notes": "The market timing could not be better. Three forces are converging: AI maturity, cloud-native adoption, and increasing regulatory complexity. Our serviceable market of $12 billion represents mid-market companies that are actively looking for solutions like ours.",
            },
            {
                "slide_number": 6,
                "layout": "timeline",
                "title": "Go-to-Market Strategy",
                "intro": "A proven land-and-expand playbook that drives efficient growth through product-led acquisition.",
                "timeline": [
                    {"year": "Q1 2025", "event": "Launch self-serve freemium tier targeting individual contributors and small teams"},
                    {"year": "Q2 2025", "event": "Partner integrations with Salesforce AppExchange and HubSpot Marketplace"},
                    {"year": "Q3 2025", "event": "Enterprise sales team ramp — target Fortune 1000 accounts with pilot programs"},
                    {"year": "Q4 2025", "event": "International expansion into UK and DACH markets via channel partners"},
                    {"year": "H1 2026", "event": "Platform API launch — enable third-party developers to build on our ecosystem"},
                ],
                "speaker_notes": "Our go-to-market is product-led. We start with a freemium tier that lets individual users experience the value immediately. As usage grows within an organisation, we convert teams to paid plans. Enterprise deals follow naturally. This playbook has been validated by companies like Slack, Notion, and Figma.",
            },
            {
                "slide_number": 7,
                "layout": "stats_bar",
                "title": "Traction & Proof Points",
                "intro": "Early metrics demonstrate strong product-market fit and accelerating growth momentum.",
                "highlights": [
                    {"label": "MRR", "value": "$145K"},
                    {"label": "Customers", "value": "320+"},
                    {"label": "NRR", "value": "135%"},
                    {"label": "MoM Growth", "value": "18%"},
                ],
                "bullets": [
                    "Grew from $0 to $145K MRR in just 9 months since public launch, with zero paid acquisition spend.",
                    "Net revenue retention of 135% proves that existing customers are expanding their usage significantly.",
                    "Customer acquisition cost (CAC) payback period is under 4 months, well below the industry benchmark of 12.",
                    "Featured in TechCrunch, Product Hunt #1 Product of the Day, and Forbes 30 Under 30 nominee.",
                ],
                "speaker_notes": "These numbers tell a clear story: customers love the product, they expand their usage, and they tell their peers. Our 135% NRR means we could stop acquiring new customers entirely and still grow 35% annually from expansion alone.",
            },
            {
                "slide_number": 8,
                "layout": "table",
                "title": "Unit Economics & Business Model",
                "intro": "A SaaS model with strong margins, efficient growth, and a clear path to profitability.",
                "table": {
                    "headers": ["Metric", "Current", "Year 2 Target", "Year 3 Target"],
                    "rows": [
                        ["ARR", "$1.7M", "$8.5M", "$24M"],
                        ["Gross Margin", "78%", "82%", "85%"],
                        ["CAC Payback", "4 months", "3 months", "3 months"],
                        ["LTV:CAC Ratio", "6.2x", "8.0x", "10.0x"],
                        ["Burn Multiple", "1.8x", "1.2x", "0.8x"],
                    ],
                },
                "speaker_notes": "Our unit economics are already best-in-class for our stage. A 78% gross margin with a 4-month CAC payback gives us the confidence to invest aggressively in growth. By Year 3, we project reaching cash-flow breakeven with an LTV:CAC ratio exceeding 10x.",
            },
            {
                "slide_number": 9,
                "layout": "content_image",
                "title": "The Team",
                "intro": "A world-class founding team with deep domain expertise, technical excellence, and proven execution.",
                "bullets": [
                    "CEO — Former VP Product at a $2B enterprise SaaS company, 15 years of industry experience.",
                    "CTO — Ex-Google Staff Engineer, led teams of 50+ engineers building ML infrastructure at scale.",
                    "VP Sales — Built and scaled the sales organisation at a unicorn from $1M to $40M ARR.",
                    "Head of Design — Award-winning product designer, previously led UX at a top design consultancy.",
                    "Advisors include two Fortune 500 CIOs and the former CEO of a publicly traded SaaS company.",
                ],
                "image_query": "diverse professional executive team standing together in modern office",
                "speaker_notes": "We have assembled exactly the right team for this challenge. Our CEO brings the domain knowledge, our CTO brings the technical vision, and our VP Sales has done this exact scaling journey before. Combined, the founding team has over 40 years of relevant experience.",
            },
            {
                "slide_number": 10,
                "layout": "closing_cta",
                "title": "Investment Ask",
                "intro": f"We are raising a $5M Series A to accelerate growth and capture the {topic} market.",
                "highlights": [
                    {"label": "Raising", "value": "$5M"},
                    {"label": "Runway", "value": "24 Months"},
                    {"label": "Target ARR", "value": "$24M"},
                ],
                "bullets": [
                    "60% of funds allocated to engineering and product — expanding AI capabilities and platform reliability.",
                    "30% to sales and marketing — building the enterprise sales team and scaling demand generation.",
                    "10% to operations — strengthening compliance, security certifications, and customer success.",
                    "Targeting $24M ARR within 24 months, positioning for a strong Series B at 3-4x step-up.",
                ],
                "speaker_notes": f"We are raising $5M to take {topic} from early traction to market leadership. The funds will primarily go toward product and go-to-market. With our current growth trajectory and unit economics, this round gives us 24 months of runway to reach $24M ARR and a clear path to Series B.",
            },
        ]
        scenes = [
            {
                "scene_number": idx,
                "duration_seconds": 5,
                "description": f"Cinematic brand scene {idx}: {topic}, soft bokeh lighting, 4K",
                "voiceover": f"Scene {idx}: {topic}. Discover a better way forward.",
            }
            for idx in range(1, 13)
        ]
        return {"slide_data": {"slides": slides}, "video_script": {"duration_seconds": 60, "scenes": scenes}}


# ---------------------------------------------------------------------------
# Style Dictionary Compiler
# ---------------------------------------------------------------------------

class StyleDictionaryCompiler:
    """Produces a Style Dictionary–compatible token tree from a BrandKit row."""

    def compile(self, brand_kit) -> dict[str, Any]:
        primary = brand_kit.primary_color or "#0F766E"
        secondary = brand_kit.secondary_color or "#F59E0B"
        ink = "#11201E"
        paper = "#F8F5EC"
        return {
            "color": {
                "primary":   {"value": primary,   "type": "color"},
                "secondary": {"value": secondary, "type": "color"},
                "ink":       {"value": ink,        "type": "color"},
                "paper":     {"value": paper,      "type": "color"},
                "surface":   {"value": _mix(primary, "#FFFFFF", 0.88), "type": "color"},
            },
            "font": {
                "heading": {"value": "Inter",       "type": "fontFamily"},
                "body":    {"value": "Inter",       "type": "fontFamily"},
                "mono":    {"value": "JetBrains Mono", "type": "fontFamily"},
                "sourceUrl": {"value": brand_kit.font_url or "https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap", "type": "other"},
            },
            "spacing": {
                "sm":  {"value": "8px",  "type": "spacing"},
                "md":  {"value": "16px", "type": "spacing"},
                "lg":  {"value": "32px", "type": "spacing"},
                "xl":  {"value": "64px", "type": "spacing"},
            },
            "borderRadius": {
                "sm":  {"value": "8px",  "type": "borderRadius"},
                "md":  {"value": "16px", "type": "borderRadius"},
                "pill": {"value": "999px", "type": "borderRadius"},
            },
            "logoUrl": brand_kit.logo_url,
            "compiledAt": datetime.now(timezone.utc).isoformat(),
            "compiledBy": "AutoPitch Studio / Style Dictionary",
        }


def _mix(hex1: str, hex2: str, t: float) -> str:
    """Linear-interpolate between two hex colours (t=0 → hex1, t=1 → hex2)."""
    def parse(h: str):
        h = h.lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    r1, g1, b1 = parse(hex1)
    r2, g2, b2 = parse(hex2)
    r = round(r1 + (r2 - r1) * t)
    g = round(g1 + (g2 - g1) * t)
    b = round(b1 + (b2 - b1) * t)
    return f"#{r:02X}{g:02X}{b:02X}"


# ---------------------------------------------------------------------------
# SVG Asset Generator
# ---------------------------------------------------------------------------

CHART_TYPES = [
    "bar", "line", "donut", "scatter", "area",
    "bar", "line", "donut", "scatter", "area",
]


class SvgAssetGenerator:
    """Generates a rich SVG background / chart per slide using the brand palette."""

    def generate(self, slide_data: dict[str, Any], brand_tokens: dict[str, Any]) -> list[dict[str, str]]:
        primary   = brand_tokens["color"]["primary"]["value"]
        secondary = brand_tokens["color"]["secondary"]["value"]
        ink       = brand_tokens["color"]["ink"]["value"]
        paper     = brand_tokens["color"]["paper"]["value"]
        assets: list[dict[str, str]] = []

        for slide in slide_data["slides"]:
            idx = slide["slide_number"] - 1
            chart_type = CHART_TYPES[idx % len(CHART_TYPES)]
            svg = self._render(slide, chart_type, primary, secondary, ink, paper)
            digest = hashlib.sha1(svg.encode()).hexdigest()[:8]
            name = f"slide-{slide['slide_number']}-{digest}.svg"
            assets.append({"slide_number": str(slide["slide_number"]), "name": name, "svg": svg})
        return assets

    def _render(self, slide: dict, chart: str, p: str, s: str, ink: str, paper: str) -> str:
        W, H = 1280, 720
        title = slide["title"]
        n = slide["slide_number"]

        # Decorative background blobs
        blobs = (
            f'<circle cx="{W*0.92}" cy="{H*0.12}" r="210" fill="{p}" opacity="0.18"/>'
            f'<circle cx="{W*0.08}" cy="{H*0.88}" r="150" fill="{s}" opacity="0.14"/>'
            f'<path d="M{W*0.55} {H*0.78} Q{W*0.7} {H*0.5} {W*0.9} {H*0.72}" '
            f'stroke="{p}" stroke-width="3" fill="none" opacity="0.22"/>'
        )

        chart_svg = {
            "bar":     self._bar_chart(p, s, ink),
            "line":    self._line_chart(p, s),
            "donut":   self._donut_chart(p, s),
            "scatter": self._scatter(p, s),
            "area":    self._area_chart(p, s),
        }.get(chart, self._bar_chart(p, s, ink))

        body = "\n".join(f'  <text x="820" y="{220 + i*38}" font-size="20" font-family="Inter" fill="{ink}" opacity="0.72">• {b[:60]}</text>'
                          for i, b in enumerate(slide.get("bullets", [])[:3]))

        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
            f'<rect width="{W}" height="{H}" fill="{paper}"/>'
            f'{blobs}'
            f'<rect width="{W}" height="6" fill="{p}"/>'
            f'<text x="52" y="82" font-size="52" font-weight="700" font-family="Inter" fill="{ink}">{title}</text>'
            f'<text x="52" y="118" font-size="18" font-family="Inter" fill="{p}" opacity="0.8">Slide {n}</text>'
            f'<g transform="translate(52,160)">{chart_svg}</g>'
            f'{body}'
            f'<text x="{W-40}" y="{H-18}" font-size="13" text-anchor="end" font-family="Inter" fill="{ink}" opacity="0.35">AutoPitch Studio</text>'
            f'</svg>'
        )

    def _bar_chart(self, p, s, ink):
        vals = [72, 88, 61, 95, 79, 83]
        bars = ""
        for i, v in enumerate(vals):
            x = i * 90
            h = v * 1.8
            c = p if i % 2 == 0 else s
            bars += f'<rect x="{x}" y="{180-h}" width="68" height="{h}" rx="6" fill="{c}" opacity="0.9"/>'
            bars += f'<text x="{x+34}" y="198" text-anchor="middle" font-size="13" font-family="Inter" fill="{ink}" opacity="0.6">Q{i+1}</text>'
        return f'<g>{bars}</g>'

    def _line_chart(self, p, s):
        pts = [(0,140),(80,110),(160,125),(240,80),(320,90),(400,55),(480,70)]
        d = " ".join(f"{'M' if i==0 else 'L'}{x},{y}" for i,(x,y) in enumerate(pts))
        dots = "".join(f'<circle cx="{x}" cy="{y}" r="5" fill="{s}"/>' for x,y in pts)
        area_pts = f"M0,160 {' '.join(f'L{x},{y}' for x,y in pts)} L480,160 Z"
        return f'<path d="{area_pts}" fill="{p}" opacity="0.12"/><path d="{d}" stroke="{p}" stroke-width="3" fill="none"/>{dots}'

    def _donut_chart(self, p, s):
        def arc(cx, cy, r, start_deg, end_deg, color):
            s_r, e_r = math.radians(start_deg - 90), math.radians(end_deg - 90)
            x1, y1 = cx + r*math.cos(s_r), cy + r*math.sin(s_r)
            x2, y2 = cx + r*math.cos(e_r), cy + r*math.sin(e_r)
            large = 1 if (end_deg - start_deg) > 180 else 0
            return f'<path d="M{cx},{cy} L{x1:.1f},{y1:.1f} A{r},{r} 0 {large},1 {x2:.1f},{y2:.1f} Z" fill="{color}" opacity="0.88"/>'
        slices = [(62, p), (25, s), (13, _mix(p, s, 0.5))]
        total = 0
        paths = ""
        for pct, c in slices:
            paths += arc(120, 100, 95, total*3.6, (total+pct)*3.6, c)
            total += pct
        return f'<g>{paths}<circle cx="120" cy="100" r="45" fill="#F8F5EC"/></g>'

    def _scatter(self, p, s):
        import random; rng = random.Random(42)
        dots = "".join(f'<circle cx="{rng.randint(10,460)}" cy="{rng.randint(10,160)}" r="{rng.randint(4,10)}" fill="{p if rng.random()>0.4 else s}" opacity="0.7"/>' for _ in range(28))
        return f'<g>{dots}</g>'

    def _area_chart(self, p, s):
        pts = [(0,150),(70,120),(140,135),(210,90),(280,100),(350,60),(420,75),(490,45)]
        d = " ".join(f"{'M' if i==0 else 'L'}{x},{y}" for i,(x,y) in enumerate(pts))
        area = f"M0,160 {' '.join(f'L{x},{y}' for x,y in pts)} L490,160 Z"
        return f'<path d="{area}" fill="{p}" opacity="0.25"/><path d="{d}" stroke="{p}" stroke-width="2.5" fill="none"/><path d="{area}" fill="{s}" opacity="0.08"/>'


# ---------------------------------------------------------------------------
# Storage Client  (local filesystem → S3 if configured)
# ---------------------------------------------------------------------------

class StorageClient:
    def put_json(self, project_id: str, filename: str, payload: Any) -> str:
        folder = _project_dir(project_id)
        (folder / filename).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return _local_url(project_id, filename)

    def put_file(self, project_id: str, filename: str, src_path: str) -> str:
        dest = _project_dir(project_id) / filename
        shutil.copy2(src_path, dest)
        return _local_url(project_id, filename)

    def put_bytes(self, project_id: str, filename: str, data: bytes) -> str:
        dest = _project_dir(project_id) / filename
        dest.write_bytes(data)
        return _local_url(project_id, filename)

    def put_svg_zip(self, project_id: str, filename: str, svg_assets: list[dict[str, str]]) -> str:
        folder = _project_dir(project_id)
        zip_path = folder / filename
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for asset in svg_assets:
                svg_name = asset.get("name", f"slide-{asset.get('slide_number', 'unknown')}.svg")
                svg_content = asset.get("svg", "")
                
                # Write individual SVG file to disk
                svg_file = folder / svg_name
                svg_file.write_text(svg_content, encoding="utf-8")
                
                # Add it to the ZIP
                zf.writestr(svg_name, svg_content)
                
        return _local_url(project_id, filename)


# ---------------------------------------------------------------------------
# PPTX Microservice Client
# ---------------------------------------------------------------------------

class PptxServiceClient:
    # The pptx-service writes files to its own pptx-output/ folder.
    # We resolve that directory relative to the backend artifact root so we
    # can copy the finished file into the backend artifact store.
    _PPTX_SERVICE_OUT = Path(__file__).parent.parent.parent.parent / "pptx-service" / "pptx-output"

    def build_deck(self, project_id: str, slide_data: dict, brand_tokens: dict, svg_assets: list) -> str:
        try:
            resp = httpx.post(
                f"{settings.pptx_service_url}/render",
                json={"projectId": project_id, "slideData": slide_data, "brandTokens": brand_tokens, "svgAssets": svg_assets},
                timeout=60,
            )
            resp.raise_for_status()
            # The service returns a downloadUrl pointing to itself; we copy the
            # file into the backend artifact directory so the /api/files route
            # can serve it directly from the same location as the video/audio.
            self._copy_pptx_to_artifacts(project_id)
            url = resp.json().get("downloadUrl") or resp.json().get("url", "")
            return url or _local_url(project_id, "deck.pptx")
        except Exception as exc:
            log.warning("PPTX service error: %s", exc)
            return _local_url(project_id, "deck.pptx")

    def _copy_pptx_to_artifacts(self, project_id: str) -> None:
        """Copy deck.pptx from pptx-service output into the backend artifact dir."""
        src = self._PPTX_SERVICE_OUT / project_id / "deck.pptx"
        if not src.exists():
            log.warning("PPTX copy: source not found at %s", src)
            return
        dest_dir = _project_dir(project_id)
        dest = dest_dir / "deck.pptx"
        try:
            shutil.copy2(src, dest)
            log.info("PPTX copied to artifacts: %s", dest)
        except Exception as exc:
            log.warning("PPTX copy failed: %s", exc)



# ---------------------------------------------------------------------------
# ComfyUI Client  (local GPU, AnimateDiff)
# ---------------------------------------------------------------------------

COMFY_DEFAULT_WORKFLOW = {
    "3": {"class_type": "KSampler", "inputs": {"cfg": 7, "denoise": 1, "model": ["4", 0], "negative": ["7", 0], "positive": ["6", 0], "sampler_name": "euler", "scheduler": "normal", "seed": 42, "steps": 20, "latent_image": ["5", 0]}},
    "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "v1-5-pruned-emaonly.ckpt"}},
    "5": {"class_type": "EmptyLatentImage", "inputs": {"batch_size": 1, "height": 512, "width": 768}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 1], "text": "PLACEHOLDER_POSITIVE"}},
    "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 1], "text": "low quality, blurry, watermark"}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "autopitch", "images": ["8", 0]}},
}


class ComfyUIClient:
    """Sends image-generation workflows to local ComfyUI and polls for results.
    Falls back to a solid-color placeholder frame PNG when ComfyUI is offline.
    """

    def render_scenes(self, project_id: str, video_script: dict, brand_tokens: dict) -> list[str]:
        primary = brand_tokens["color"]["primary"]["value"]
        clips = []
        for scene in video_script["scenes"]:
            clip_url = self._render_scene_clip(project_id, scene, primary, brand_tokens)
            clips.append(clip_url)
        return clips

    def _render_scene_clip(self, project_id: str, scene: dict, primary: str, tokens: dict) -> str:
        scene_n = scene["scene_number"]
        filename = f"scene-{scene_n:02d}.mp4"
        out_path = _project_dir(project_id) / filename

        # Try real ComfyUI
        img_path = self._comfyui_image(scene["description"], primary)
        if img_path:
            self._image_to_clip(img_path, out_path, scene.get("duration_seconds", 5))
        else:
            # Fallback: generate a solid-colour frame with PIL, then encode with FFmpeg
            self._placeholder_clip(out_path, primary, scene["description"], scene.get("duration_seconds", 5))

        return _local_url(project_id, filename)

    def _comfyui_image(self, description: str, primary: str) -> str | None:
        try:
            wf = json.loads(json.dumps(COMFY_DEFAULT_WORKFLOW))
            wf["6"]["inputs"]["text"] = (
                f"{description}, brand color {primary}, cinematic lighting, 4K, professional photography"
            )
            with httpx.Client(timeout=120) as c:
                r = c.post(f"{settings.comfyui_url}/prompt", json={"prompt": wf})
                r.raise_for_status()
                prompt_id = r.json()["prompt_id"]
                # Poll history
                for _ in range(60):
                    time.sleep(2)
                    hist = c.get(f"{settings.comfyui_url}/history/{prompt_id}").json()
                    if prompt_id in hist:
                        outputs = hist[prompt_id]["outputs"]
                        for node_out in outputs.values():
                            imgs = node_out.get("images", [])
                            if imgs:
                                img_info = imgs[0]
                                img_resp = c.get(
                                    f"{settings.comfyui_url}/view",
                                    params={"filename": img_info["filename"], "subfolder": img_info.get("subfolder", ""), "type": "output"},
                                )
                                tmp = Path(tempfile.mkstemp(suffix=".png")[1])
                                tmp.write_bytes(img_resp.content)
                                return str(tmp)
        except Exception as exc:
            log.info("ComfyUI unavailable: %s", exc)
        return None

    def _image_to_clip(self, img_path: str, out_path: Path, duration: int) -> None:
        try:
            import ffmpeg  # type: ignore
            (
                ffmpeg
                .input(img_path, loop=1, t=duration, framerate=30)
                .filter("zoompan", z="min(zoom+0.0008,1.5)", d=f"{duration*25}", s="1280x720")
                .output(str(out_path), vcodec="libx264", pix_fmt="yuv420p", r=30)
                .overwrite_output()
                .run(quiet=True)
            )
        except Exception as exc:
            log.warning("ffmpeg image-to-clip failed: %s", exc)
            self._placeholder_clip(out_path, "#333333", "", duration)

    def _placeholder_clip(self, out_path: Path, color: str, label: str, duration: int) -> None:
        """Create a coloured placeholder clip with text overlay using FFmpeg lavfi."""
        try:
            hex_color = f"0x{color.lstrip('#')}"
            
            # Sanitize text: strip characters that break drawtext filter parsing
            safe_text = ""
            for char in label:
                if char.isalnum() or char in " -_().!?/":
                    safe_text += char
            
            if len(safe_text) > 80:
                safe_text = safe_text[:77] + "..."
                
            # Resolve system font path to avoid Fontconfig config issues (especially on Windows)
            fontfile_arg = ""
            if os.name == "nt":
                possible_fonts = [
                    "C:/Windows/Fonts/arial.ttf",
                    "C:/Windows/Fonts/Calibri.ttf",
                    "C:/Windows/Fonts/SegoeUI.ttf"
                ]
                for pf in possible_fonts:
                    if os.path.exists(pf):
                        # Escape the colon for the FFmpeg filter graph parser (e.g. C\:/Windows/...)
                        escaped = pf.replace(":", "\\:")
                        fontfile_arg = f":fontfile='{escaped}'"
                        break
            else:
                possible_fonts = [
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                    "/usr/share/fonts/TTF/DejaVuSans.ttf",
                    "/System/Library/Fonts/Helvetica.ttc",
                ]
                for pf in possible_fonts:
                    if os.path.exists(pf):
                        fontfile_arg = f":fontfile='{pf}'"
                        break

            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", f"color=c={hex_color}:s=1280x720:d={duration}:r=30",
                "-vf", f"drawtext=text='{safe_text}':fontcolor=white:fontsize=48:box=1:boxcolor=black@0.5:boxborderw=10:x=(w-text_w)/2:y=(h-text_h)/2{fontfile_arg}",
                "-vcodec", "libx264", "-pix_fmt", "yuv420p",
                str(out_path),
            ]
            subprocess.run(cmd, check=True, capture_output=True)
        except subprocess.CalledProcessError as exc:
            stderr_str = exc.stderr.decode(errors="ignore") if exc.stderr else ""
            stdout_str = exc.stdout.decode(errors="ignore") if exc.stdout else ""
            log.warning(
                "placeholder clip ffmpeg command failed (exit code %s):\nSTDOUT: %s\nSTDERR: %s",
                exc.returncode, stdout_str, stderr_str
            )
            out_path.write_bytes(b"")
        except Exception as exc:
            log.warning("placeholder clip failed: %s", exc)
            out_path.write_bytes(b"")


# ---------------------------------------------------------------------------
# Audio / TTS Service  (pyttsx3 local OR Coqui TTS OR stub)
# ---------------------------------------------------------------------------

class AudioService:
    def synthesize(self, project_id: str, video_script: dict) -> str:
        filename = "voiceover.wav"
        out_path = _project_dir(project_id) / filename
        full_text = " ".join(s["voiceover"] for s in video_script.get("scenes", []))

        if settings.tts_provider == "coqui":
            self._coqui(full_text, out_path)
        elif settings.tts_provider == "pyttsx3":
            self._pyttsx3(full_text, out_path)
        else:
            log.warning("TTS provider=stub – generating silent audio")
            self._silent(out_path, duration=video_script.get("duration_seconds", 60))

        return _local_url(project_id, filename)

    def _pyttsx3(self, text: str, out_path: Path) -> None:
        try:
            import pyttsx3  # type: ignore
            engine = pyttsx3.init()
            engine.setProperty("rate", 165)
            engine.save_to_file(text, str(out_path))
            engine.runAndWait()
        except Exception as exc:
            log.warning("pyttsx3 failed: %s", exc)
            self._silent(out_path)

    def _coqui(self, text: str, out_path: Path) -> None:
        try:
            from TTS.api import TTS  # type: ignore
            tts = TTS(model_name=settings.coqui_model, progress_bar=False)
            tts.tts_to_file(text=text, file_path=str(out_path))
        except Exception as exc:
            log.warning("Coqui TTS failed: %s", exc)
            self._silent(out_path)

    def _silent(self, out_path: Path, duration: int = 60) -> None:
        try:
            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=mono",
                "-t", str(duration), "-acodec", "pcm_s16le",
                str(out_path),
            ]
            subprocess.run(cmd, check=True, capture_output=True)
        except Exception:
            out_path.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")


# ---------------------------------------------------------------------------
# Whisper STT
# ---------------------------------------------------------------------------

class WhisperTranscriber:
    _model = None

    def _get_model(self):
        if WhisperTranscriber._model is None:
            try:
                import whisper  # type: ignore
                WhisperTranscriber._model = whisper.load_model(settings.whisper_model)
                log.info("Whisper model '%s' loaded", settings.whisper_model)
            except Exception as exc:
                log.warning("Whisper load failed: %s", exc)
        return WhisperTranscriber._model

    def transcribe(self, audio_path: str) -> str:
        model = self._get_model()
        if model is None:
            return ""
        try:
            result = model.transcribe(audio_path, fp16=False)
            return result.get("text", "").strip()
        except Exception as exc:
            log.warning("Whisper transcribe failed: %s", exc)
            return ""


# ---------------------------------------------------------------------------
# FFmpeg Composer
# ---------------------------------------------------------------------------

class FFmpegComposer:
    """Stitches scene clips + voiceover into a final 1080p MP4."""

    def compose(self, project_id: str, scene_clips: list[str], voiceover_url: str) -> str:
        filename = "final.mp4"
        out_path = _project_dir(project_id) / filename
        audio_path = self._resolve_local(voiceover_url, project_id, "voiceover.wav")
        clip_paths = [self._resolve_local(u, project_id, Path(u).name) for u in scene_clips]

        try:
            self._compose_ffmpeg(clip_paths, audio_path, out_path)
        except Exception as exc:
            log.error("FFmpeg compose error: %s", exc)
            # Fallback: just concatenate clips without audio sync
            self._simple_concat(clip_paths, out_path)

        return _local_url(project_id, filename)

    def _compose_ffmpeg(self, clips: list[str], audio: str, out: Path) -> None:
        """Concatenate clips, mix with voiceover, scale to 1280x720 using raw CLI."""
        valid_clips = [c for c in clips if Path(c).exists() and Path(c).stat().st_size > 100]
        if not valid_clips:
            raise ValueError("No valid clip inputs")

        list_file = out.parent / "concat_list.txt"
        list_file.write_text("\n".join(f"file '{Path(c).name}'" for c in valid_clips), encoding="utf-8")
        
        # Concat video, add audio track, shortest to match length
        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-i", str(audio),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-s", "1280x720",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(out)
        ]
        
        log.info("Running composition command: %s", " ".join(cmd))
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            log.error(
                "FFmpeg composition command failed (exit code %s).\nSTDOUT:\n%s\nSTDERR:\n%s",
                res.returncode, res.stdout, res.stderr
            )
            raise RuntimeError("FFmpeg composition failed")

    def _simple_concat(self, clips: list[str], out: Path) -> None:
        valid = [c for c in clips if Path(c).exists() and Path(c).stat().st_size > 100]
        if not valid:
            out.write_bytes(b"")
            return
        list_file = out.parent / "concat_list.txt"
        list_file.write_text("\n".join(f"file '{Path(c).name}'" for c in valid), encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
             "-c", "copy", str(out)],
            capture_output=True,
        )

    def _resolve_local(self, url: str, project_id: str, fallback_name: str) -> str:
        if url.startswith("http"):
            return str(_project_dir(project_id) / Path(url).name)
        return url
