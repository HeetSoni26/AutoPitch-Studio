/**
 * AutoPitch Studio – PptxGenJS microservice
 *
 * POST /render   → build & save PPTX, return { downloadUrl, path }
 * GET  /download/:projectId → stream the PPTX file
 * GET  /health   → liveness check
 */
import express from 'express';
import fs from 'node:fs/promises';
import { createReadStream, existsSync } from 'node:fs';
import path from 'node:path';
import PptxGenJS from 'pptxgenjs';

const app = express();
app.use(express.json({ limit: '30mb' }));

const OUT_ROOT = process.env.PPTX_OUT_DIR || path.join(process.cwd(), 'pptx-output');
const BACKEND_BASE = process.env.BACKEND_FILES_URL || 'http://localhost:8000/api/files';

// ── helpers ──────────────────────────────────────────────────────────────────

function token(tokens, pathValue, fallback) {
  const val = pathValue.split('.').reduce((obj, key) => obj?.[key], tokens);
  return (val?.value ?? val) || fallback;
}

function stripHash(hex) {
  return String(hex || '').replace('#', '');
}

function hexToRgb(hex) {
  const h = hex.replace('#', '');
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
  };
}

// ── routes ────────────────────────────────────────────────────────────────────

app.get('/health', (_req, res) => res.json({ status: 'ok', service: 'pptx-microservice' }));

app.post('/render', async (req, res) => {
  const { projectId, slideData, brandTokens, svgAssets } = req.body;
  if (!projectId || !slideData?.slides || !brandTokens) {
    return res.status(400).json({ error: 'projectId, slideData.slides, and brandTokens are required' });
  }

  const primaryHex  = token(brandTokens, 'color.primary',   '#0F766E');
  const secondaryHex = token(brandTokens, 'color.secondary', '#F59E0B');
  const inkHex      = token(brandTokens, 'color.ink',       '#11201E');
  const paperHex    = token(brandTokens, 'color.paper',     '#F8F5EC');
  const headFont    = token(brandTokens, 'font.heading',    'Inter');
  const bodyFont    = token(brandTokens, 'font.body',       'Inter');

  const primary   = stripHash(primaryHex);
  const secondary = stripHash(secondaryHex);
  const ink       = stripHash(inkHex);
  const paper     = stripHash(paperHex);

  const pptx = new PptxGenJS();
  pptx.layout  = 'LAYOUT_WIDE'; // 13.33" × 7.5"
  pptx.author  = 'AutoPitch Studio';
  pptx.subject = 'AI-generated pitch deck';
  pptx.company = 'AutoPitch Studio';
  pptx.lang    = 'en-US';

  for (const [slideIdx, slideInput] of slideData.slides.entries()) {
    const slide = pptx.addSlide();
    const isTitle = slideIdx === 0;

    // ── Background ────────────────────────────────────────────────────────
    slide.background = { color: paper };

    // ── Primary accent bar (top) ──────────────────────────────────────────
    slide.addShape(pptx.ShapeType.rect, {
      x: 0, y: 0, w: 13.333, h: 0.12,
      fill: { color: primary }, line: { transparency: 100 },
    });

    // ── Decorative circle (top-right) ─────────────────────────────────────
    slide.addShape(pptx.ShapeType.ellipse, {
      x: 10.8, y: -0.55, w: 3.5, h: 3.5,
      fill: { color: primary, transparency: 88 },
      line: { color: primary, transparency: 60, width: 2 },
    });

    // ── Secondary accent dot (bottom-left) ───────────────────────────────
    slide.addShape(pptx.ShapeType.ellipse, {
      x: -0.6, y: 5.5, w: 2.2, h: 2.2,
      fill: { color: secondary, transparency: 82 },
      line: { transparency: 100 },
    });

    // ── Slide number badge ────────────────────────────────────────────────
    const slideNumStr = String(slideInput.slide_number ?? slideIdx + 1);
    slide.addShape(pptx.ShapeType.rect, {
      x: 0.5, y: 0.22, w: 0.42, h: 0.42,
      fill: { color: primary }, line: { transparency: 100 }, rounding: true,
    });
    slide.addText(slideNumStr, {
      x: 0.5, y: 0.22, w: 0.42, h: 0.42,
      fontSize: 11, bold: true, color: 'FFFFFF',
      align: 'center', valign: 'middle', fontFace: headFont,
    });

    // ── Title ─────────────────────────────────────────────────────────────
    slide.addText(String(slideInput.title || 'Untitled'), {
      x: 0.75, y: 0.78, w: 8.2, h: 0.9,
      fontFace: headFont, fontSize: isTitle ? 40 : 34,
      bold: true, color: ink, margin: 0,
    });

    // ── Divider line ──────────────────────────────────────────────────────
    slide.addShape(pptx.ShapeType.line, {
      x: 0.75, y: 1.82, w: 8.2, h: 0,
      line: { color: secondary, width: 2.5 },
    });

    // ── Bullets ───────────────────────────────────────────────────────────
    const bullets = (slideInput.bullets || []).map((item) => ({
      text: item,
      options: { bullet: { code: '25CF', color: secondary, indent: 14 }, hanging: 6 },
    }));
    if (bullets.length) {
      slide.addText(bullets, {
        x: 0.85, y: 2.05, w: 7.0, h: 4.0,
        fontFace: bodyFont, fontSize: 16,
        color: ink, breakLine: false, fit: 'shrink', valign: 'top',
      });
    }

    // ── Speaker notes ─────────────────────────────────────────────────────
    slide.addNotes(String(slideInput.speaker_notes || ''));

    // ── Footer ────────────────────────────────────────────────────────────
    slide.addText('AutoPitch Studio  ·  AI-generated, human-refined', {
      x: 0.5, y: 7.15, w: 12.3, h: 0.22,
      fontSize: 9, color: ink, transparency: 55,
      fontFace: bodyFont, align: 'right',
    });
  }

  // ── Write file ────────────────────────────────────────────────────────────
  const outDir  = path.join(OUT_ROOT, projectId);
  await fs.mkdir(outDir, { recursive: true });
  const outPath = path.join(outDir, 'deck.pptx');
  await pptx.writeFile({ fileName: outPath });

  const downloadUrl = `${BACKEND_BASE}/${projectId}/deck.pptx`;

  // Also copy to the backend artifact directory if env var is set
  const backendArtifacts = process.env.BACKEND_ARTIFACT_DIR;
  if (backendArtifacts) {
    const destDir = path.join(backendArtifacts, projectId);
    await fs.mkdir(destDir, { recursive: true });
    await fs.copyFile(outPath, path.join(destDir, 'deck.pptx'));
  }

  res.json({ path: outPath, downloadUrl, url: downloadUrl });
});

app.get('/download/:projectId', (req, res) => {
  const filePath = path.join(OUT_ROOT, req.params.projectId, 'deck.pptx');
  if (!existsSync(filePath)) return res.status(404).json({ error: 'Not found' });
  res.setHeader('Content-Type', 'application/vnd.openxmlformats-officedocument.presentationml.presentation');
  res.setHeader('Content-Disposition', `attachment; filename="autopitch-deck.pptx"`);
  createReadStream(filePath).pipe(res);
});

// ── Start ─────────────────────────────────────────────────────────────────────
const port = Number(process.env.PORT || 4100);
app.listen(port, () => console.log(`✅ PPTX microservice listening on :${port}`));
