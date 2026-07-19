/**
 * AutoPitch Studio – PptxGenJS microservice (v2 — Multi-Layout Renderer)
 *
 * POST /render   → build & save PPTX, return { downloadUrl, path }
 * GET  /download/:projectId → stream the PPTX file
 * GET  /health   → liveness check
 *
 * Supports 8 slide layout types:
 *   title_hero, content_image, two_column, stats_bar,
 *   table, timeline, quote_highlight, closing_cta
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

// ── Constants ────────────────────────────────────────────────────────────────

const SLIDE_W = 13.333;
const SLIDE_H = 7.5;
const MARGIN_L = 0.75;
const MARGIN_R = 0.75;
const CONTENT_W = SLIDE_W - MARGIN_L - MARGIN_R;

// ── Helpers ──────────────────────────────────────────────────────────────────

function tokenVal(tokens, pathStr, fallback) {
  const val = pathStr.split('.').reduce((obj, key) => obj?.[key], tokens);
  return (val?.value ?? val) || fallback;
}

function strip(hex) {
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

/** Mix two hex colors. t=0 → c1, t=1 → c2. Returns hex WITHOUT #. */
function mixColor(c1, c2, t) {
  const a = hexToRgb(c1), b = hexToRgb(c2);
  const r = Math.round(a.r + (b.r - a.r) * t);
  const g = Math.round(a.g + (b.g - a.g) * t);
  const bl = Math.round(a.b + (b.b - a.b) * t);
  return [r, g, bl].map(v => v.toString(16).padStart(2, '0')).join('');
}

/** Derive an extended palette from the brand tokens. */
function derivePalette(brandTokens) {
  const primary   = strip(tokenVal(brandTokens, 'color.primary',   '#0F766E'));
  const secondary = strip(tokenVal(brandTokens, 'color.secondary', '#F59E0B'));
  const ink       = strip(tokenVal(brandTokens, 'color.ink',       '#11201E'));
  const paper     = strip(tokenVal(brandTokens, 'color.paper',     '#F8F5EC'));
  const headFont  = tokenVal(brandTokens, 'font.heading', 'Inter');
  const bodyFont  = tokenVal(brandTokens, 'font.body',    'Inter');

  return {
    primary,
    secondary,
    ink,
    paper,
    headFont,
    bodyFont,
    // Derived shades
    surface:   mixColor(primary, 'FFFFFF', 0.92),   // very light primary tint
    surfaceMd: mixColor(primary, 'FFFFFF', 0.85),   // slightly stronger tint
    muted:     mixColor(ink, 'FFFFFF', 0.55),        // muted text
    lightInk:  mixColor(ink, 'FFFFFF', 0.30),        // lighter than ink
    darkPaper: mixColor(paper, '000000', 0.08),      // slightly darker paper for alt rows
  };
}

// ── Shared Chrome (applied to EVERY slide) ───────────────────────────────────

function addSharedChrome(pptx, slide, slideInput, slideIdx, pal, isDark = false) {
  const bg = isDark ? pal.ink : pal.paper;
  const chromeInk = isDark ? pal.paper : pal.ink;
  const chromeMuted = isDark ? pal.muted : pal.muted;

  // Background
  slide.background = { color: bg };

  // Top accent bar
  slide.addShape(pptx.ShapeType.rect, {
    x: 0, y: 0, w: SLIDE_W, h: 0.08,
    fill: { color: pal.primary }, line: { transparency: 100 },
  });

  // Decorative circle (top-right, subtle)
  slide.addShape(pptx.ShapeType.ellipse, {
    x: 10.8, y: -0.8, w: 4.0, h: 4.0,
    fill: { color: pal.primary, transparency: 92 },
    line: { transparency: 100 },
  });

  // Slide number badge
  const num = String(slideInput.slide_number ?? slideIdx + 1);
  slide.addShape(pptx.ShapeType.rect, {
    x: 0.4, y: 0.2, w: 0.38, h: 0.38,
    fill: { color: pal.primary }, line: { transparency: 100 }, rectRadius: 0.06,
  });
  slide.addText(num, {
    x: 0.4, y: 0.2, w: 0.38, h: 0.38,
    fontSize: 10, bold: true, color: 'FFFFFF',
    align: 'center', valign: 'middle', fontFace: pal.headFont,
  });

  // Footer
  slide.addText('AutoPitch Studio  ·  AI-generated, human-refined', {
    x: 0.5, y: SLIDE_H - 0.35, w: CONTENT_W, h: 0.22,
    fontSize: 8, color: chromeMuted, transparency: 40,
    fontFace: pal.bodyFont, align: 'right',
  });

  // Speaker notes
  slide.addNotes(String(slideInput.speaker_notes || ''));
}

// ── Bullet rendering helper ──────────────────────────────────────────────────

function addBullets(slide, bullets, pal, opts = {}) {
  const {
    x = MARGIN_L + 0.1,
    y = 2.8,
    w = 6.5,
    h = 4.0,
    fontSize = 15,
  } = opts;

  if (!bullets?.length) return;

  const items = bullets.map(text => ({
    text: String(text),
    options: {
      bullet: { code: '25CF', color: pal.secondary, indent: 12 },
      paraSpaceAfter: 8,
    },
  }));

  slide.addText(items, {
    x, y, w, h,
    fontFace: pal.bodyFont, fontSize,
    color: pal.ink, valign: 'top', fit: 'shrink',
    lineSpacingMultiple: 1.3,
  });
}

// ── Highlight boxes helper ───────────────────────────────────────────────────

function addHighlightBoxes(slide, highlights, pal, opts = {}) {
  if (!highlights?.length) return;

  const { y = 2.2, boxH = 1.6 } = opts;
  const count = Math.min(highlights.length, 4);
  const gap = 0.3;
  const totalGap = gap * (count - 1);
  const boxW = (CONTENT_W - totalGap) / count;

  highlights.slice(0, 4).forEach((h, i) => {
    const bx = MARGIN_L + i * (boxW + gap);

    // Box background
    slide.addShape(slide.presLayout ? PptxGenJS.ShapeType.rect : 'rect', {
      x: bx, y, w: boxW, h: boxH,
      fill: { color: pal.surface },
      line: { color: pal.surfaceMd, width: 1.5 },
      rectRadius: 0.12,
    });

    // Value (large)
    slide.addText(String(h.value || ''), {
      x: bx, y: y + 0.2, w: boxW, h: 0.7,
      fontSize: 32, bold: true, color: pal.primary,
      align: 'center', valign: 'middle', fontFace: pal.headFont,
    });

    // Label (small, below)
    slide.addText(String(h.label || ''), {
      x: bx, y: y + 0.95, w: boxW, h: 0.45,
      fontSize: 12, color: pal.muted,
      align: 'center', valign: 'top', fontFace: pal.bodyFont,
    });
  });
}

// ── Image placeholder helper ─────────────────────────────────────────────────

function addImagePlaceholder(slide, imageQuery, pal, opts = {}) {
  if (!imageQuery) return;

  const { x = 7.8, y = 1.5, w = 4.8, h = 4.5 } = opts;

  // Gray placeholder rectangle
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x, y, w, h,
    fill: { color: pal.darkPaper },
    line: { color: pal.surfaceMd, width: 1 },
    rectRadius: 0.15,
  });

  // Camera/image icon (unicode)
  slide.addText('📷', {
    x, y: y + h * 0.3, w, h: 1.0,
    fontSize: 36, align: 'center', valign: 'middle',
  });

  // Query text
  slide.addText(String(imageQuery), {
    x: x + 0.3, y: y + h * 0.55, w: w - 0.6, h: 1.2,
    fontSize: 10, color: pal.muted, italic: true,
    align: 'center', valign: 'top', fontFace: pal.bodyFont,
    wrap: true,
  });
}

// ── Table rendering helper ───────────────────────────────────────────────────

function addDataTable(slide, tableData, pal, opts = {}) {
  if (!tableData?.headers?.length) return;

  const { x = MARGIN_L, y = 2.4, w = CONTENT_W } = opts;

  const headerRow = tableData.headers.map(h => ({
    text: String(h),
    options: {
      bold: true, color: 'FFFFFF', fill: { color: pal.primary },
      fontSize: 13, fontFace: pal.headFont, align: 'center',
      border: { pt: 0.5, color: pal.primary },
    },
  }));

  const dataRows = (tableData.rows || []).map((row, ri) =>
    row.map(cell => ({
      text: String(cell),
      options: {
        fontSize: 12, fontFace: pal.bodyFont, color: pal.ink,
        fill: { color: ri % 2 === 0 ? pal.paper : pal.darkPaper },
        align: 'center',
        border: { pt: 0.5, color: pal.surfaceMd },
      },
    }))
  );

  const colW = w / tableData.headers.length;

  slide.addTable([headerRow, ...dataRows], {
    x, y, w,
    colW: Array(tableData.headers.length).fill(colW),
    rowH: 0.55,
    margin: [4, 6, 4, 6],
    autoPage: false,
  });
}

// ═══════════════════════════════════════════════════════════════════════════════
//  LAYOUT BUILDERS
// ═══════════════════════════════════════════════════════════════════════════════

// ── 1. Title Hero ────────────────────────────────────────────────────────────

function buildTitleHero(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Large brand color block (left third)
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 0, y: 0.08, w: 4.8, h: SLIDE_H - 0.08,
    fill: { color: pal.primary },
    line: { transparency: 100 },
  });

  // Company / deck type label on color block
  slide.addText('PITCH DECK', {
    x: 0.6, y: 1.5, w: 3.8, h: 0.5,
    fontSize: 14, color: 'FFFFFF', transparency: 30,
    fontFace: pal.headFont, bold: true, letterSpacing: 4,
  });

  // Slide number on color block (override shared chrome position)
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 0.6, y: 2.2, w: 3.6, h: 0.04,
    fill: { color: 'FFFFFF', transparency: 60 },
    line: { transparency: 100 },
  });

  // Main title (right side, large)
  slide.addText(String(data.title || 'Untitled'), {
    x: 5.5, y: 1.2, w: 7.0, h: 2.5,
    fontFace: pal.headFont, fontSize: 44, bold: true,
    color: pal.ink, valign: 'bottom', wrap: true,
  });

  // Intro / tagline
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: 5.5, y: 3.9, w: 7.0, h: 1.2,
      fontFace: pal.bodyFont, fontSize: 18,
      color: pal.muted, valign: 'top', wrap: true,
      lineSpacingMultiple: 1.4,
    });
  }

  // Decorative accent line
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 5.5, y: 3.65, w: 1.5, h: 0.06,
    fill: { color: pal.secondary },
    line: { transparency: 100 },
  });

  // Image placeholder (bottom right)
  addImagePlaceholder(slide, data.image_query, pal, { x: 5.5, y: 5.2, w: 7.0, h: 1.6 });
}

// ── 2. Content + Image ───────────────────────────────────────────────────────

function buildContentImage(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: 7.5, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro paragraph
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: 7.0, h: 0.8,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true, lineSpacingMultiple: 1.3,
    });
  }

  // Bullets (left column)
  addBullets(slide, data.bullets, pal, { x: MARGIN_L + 0.1, y: 2.5, w: 6.5, h: 4.2 });

  // Image placeholder (right column)
  addImagePlaceholder(slide, data.image_query, pal, { x: 8.0, y: 0.8, w: 4.6, h: 5.8 });
}

// ── 3. Two Column ────────────────────────────────────────────────────────────

function buildTwoColumn(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title (full width)
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: CONTENT_W, h: 0.7,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true,
    });
  }

  const bullets = data.bullets || [];
  const mid = Math.ceil(bullets.length / 2);
  const leftBullets = bullets.slice(0, mid);
  const rightBullets = bullets.slice(mid);

  // Left column
  addBullets(slide, leftBullets, pal, { x: MARGIN_L + 0.1, y: 2.5, w: 5.5, h: 4.2, fontSize: 14 });

  // Vertical divider
  slide.addShape(PptxGenJS.ShapeType.line, {
    x: 6.6, y: 2.5, w: 0, h: 4.0,
    line: { color: pal.surfaceMd, width: 1.5 },
  });

  // Right column
  addBullets(slide, rightBullets, pal, { x: 6.9, y: 2.5, w: 5.5, h: 4.2, fontSize: 14 });

  // Image placeholder if provided
  if (data.image_query && rightBullets.length === 0) {
    addImagePlaceholder(slide, data.image_query, pal, { x: 7.0, y: 2.5, w: 5.5, h: 4.0 });
  }
}

// ── 4. Stats Bar ─────────────────────────────────────────────────────────────

function buildStatsBar(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: CONTENT_W, h: 0.6,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true,
    });
  }

  // Highlight boxes
  addHighlightBoxes(slide, data.highlights, pal, { y: 2.3, boxH: 1.8 });

  // Bullets below the boxes
  addBullets(slide, data.bullets, pal, { x: MARGIN_L + 0.1, y: 4.4, w: CONTENT_W - 0.2, h: 2.5, fontSize: 13 });
}

// ── 5. Table ─────────────────────────────────────────────────────────────────

function buildTable(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: CONTENT_W, h: 0.6,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true,
    });
  }

  // Table
  addDataTable(slide, data.table, pal, { y: 2.4 });
}

// ── 6. Timeline ──────────────────────────────────────────────────────────────

function buildTimeline(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: CONTENT_W, h: 0.6,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true,
    });
  }

  const events = (data.timeline || []).slice(0, 6);
  if (!events.length) return;

  const timelineY = 2.8;
  const lineY = timelineY + 0.3;

  // Horizontal connector line
  slide.addShape(PptxGenJS.ShapeType.line, {
    x: MARGIN_L + 0.5, y: lineY, w: CONTENT_W - 1.0, h: 0,
    line: { color: pal.primary, width: 3 },
  });

  const stepW = (CONTENT_W - 1.0) / events.length;

  events.forEach((evt, i) => {
    const cx = MARGIN_L + 0.5 + i * stepW + stepW / 2;

    // Circle node
    slide.addShape(PptxGenJS.ShapeType.ellipse, {
      x: cx - 0.18, y: lineY - 0.18, w: 0.36, h: 0.36,
      fill: { color: i % 2 === 0 ? pal.primary : pal.secondary },
      line: { color: 'FFFFFF', width: 2 },
    });

    // Year label (above)
    slide.addText(String(evt.year || ''), {
      x: cx - 0.8, y: timelineY - 0.65, w: 1.6, h: 0.5,
      fontSize: 12, bold: true, color: pal.primary,
      align: 'center', fontFace: pal.headFont,
    });

    // Event description (below)
    slide.addText(String(evt.event || ''), {
      x: cx - 0.9, y: lineY + 0.4, w: 1.8, h: 1.8,
      fontSize: 10, color: pal.ink, wrap: true,
      align: 'center', valign: 'top', fontFace: pal.bodyFont,
      lineSpacingMultiple: 1.2,
    });
  });
}

// ── 7. Quote / Highlight ─────────────────────────────────────────────────────

function buildQuoteHighlight(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title (small, above the quote)
  slide.addText(String(data.title || ''), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.6,
    fontFace: pal.headFont, fontSize: 20, color: pal.muted,
    bold: true,
  });

  // Large quote background block
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 1.5, y: 1.5, w: SLIDE_W - 3.0, h: 3.5,
    fill: { color: pal.surface },
    line: { transparency: 100 },
    rectRadius: 0.2,
  });

  // Left accent bar on the quote
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 1.5, y: 1.5, w: 0.12, h: 3.5,
    fill: { color: pal.primary },
    line: { transparency: 100 },
  });

  // Quote text (use intro or first bullet as the quote)
  const quoteText = data.intro || (data.bullets && data.bullets[0]) || '';
  slide.addText(`"${quoteText}"`, {
    x: 2.2, y: 1.8, w: SLIDE_W - 4.5, h: 2.5,
    fontFace: pal.headFont, fontSize: 26, color: pal.ink,
    italic: true, wrap: true, valign: 'middle',
    lineSpacingMultiple: 1.4,
  });

  // Attribution
  const attribution = (data.bullets && data.bullets[1]) || '';
  if (attribution) {
    slide.addText(`— ${attribution}`, {
      x: 2.2, y: 4.5, w: SLIDE_W - 4.5, h: 0.4,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.primary,
      bold: true,
    });
  }

  // Remaining bullets below
  if (data.bullets?.length > 2) {
    addBullets(slide, data.bullets.slice(2), pal, { x: 1.8, y: 5.3, w: CONTENT_W - 1.0, h: 1.5, fontSize: 13 });
  }
}

// ── 8. Closing CTA ───────────────────────────────────────────────────────────

function buildClosingCta(pptx, slide, data, idx, pal) {
  // Dark background variant
  addSharedChrome(pptx, slide, data, idx, pal, true);

  // Override top bar to secondary
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: 0, y: 0, w: SLIDE_W, h: 0.08,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Large title
  slide.addText(String(data.title || 'Let\'s Talk'), {
    x: MARGIN_L, y: 0.8, w: CONTENT_W, h: 1.5,
    fontFace: pal.headFont, fontSize: 44, bold: true,
    color: 'FFFFFF', valign: 'bottom',
  });

  // Accent line
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 2.45, w: 2.0, h: 0.06,
    fill: { color: pal.secondary },
    line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 2.7, w: 7.5, h: 1.0,
      fontFace: pal.bodyFont, fontSize: 18, color: pal.surface,
      wrap: true, lineSpacingMultiple: 1.4,
    });
  }

  // Highlight boxes (on dark background — light fill)
  if (data.highlights?.length) {
    const count = Math.min(data.highlights.length, 4);
    const gap = 0.3;
    const totalGap = gap * (count - 1);
    const boxW = (CONTENT_W - totalGap) / count;
    const boxY = 4.0;

    data.highlights.slice(0, 4).forEach((h, i) => {
      const bx = MARGIN_L + i * (boxW + gap);

      slide.addShape(PptxGenJS.ShapeType.rect, {
        x: bx, y: boxY, w: boxW, h: 1.4,
        fill: { color: 'FFFFFF', transparency: 90 },
        line: { color: 'FFFFFF', transparency: 70, width: 1 },
        rectRadius: 0.1,
      });

      slide.addText(String(h.value || ''), {
        x: bx, y: boxY + 0.15, w: boxW, h: 0.6,
        fontSize: 28, bold: true, color: pal.secondary,
        align: 'center', valign: 'middle', fontFace: pal.headFont,
      });

      slide.addText(String(h.label || ''), {
        x: bx, y: boxY + 0.8, w: boxW, h: 0.4,
        fontSize: 11, color: pal.surface,
        align: 'center', valign: 'top', fontFace: pal.bodyFont,
      });
    });
  }

  // Bullets
  if (data.bullets?.length) {
    const items = data.bullets.map(text => ({
      text: String(text),
      options: {
        bullet: { code: '25CF', color: pal.secondary, indent: 12 },
        paraSpaceAfter: 6,
      },
    }));
    slide.addText(items, {
      x: MARGIN_L + 0.1, y: 5.6, w: CONTENT_W - 0.2, h: 1.4,
      fontFace: pal.bodyFont, fontSize: 13,
      color: pal.surface, valign: 'top', fit: 'shrink',
      lineSpacingMultiple: 1.2,
    });
  }
}

// ── Fallback: Default content slide ──────────────────────────────────────────

function buildDefaultContent(pptx, slide, data, idx, pal) {
  addSharedChrome(pptx, slide, data, idx, pal);

  // Title
  slide.addText(String(data.title || 'Untitled'), {
    x: MARGIN_L, y: 0.5, w: CONTENT_W, h: 0.8,
    fontFace: pal.headFont, fontSize: 32, bold: true, color: pal.ink,
  });

  // Accent underline
  slide.addShape(PptxGenJS.ShapeType.rect, {
    x: MARGIN_L, y: 1.35, w: 1.2, h: 0.05,
    fill: { color: pal.secondary }, line: { transparency: 100 },
  });

  // Intro
  if (data.intro) {
    slide.addText(String(data.intro), {
      x: MARGIN_L, y: 1.55, w: CONTENT_W, h: 0.7,
      fontFace: pal.bodyFont, fontSize: 14, color: pal.lightInk,
      italic: true, wrap: true,
    });
  }

  // Bullets
  addBullets(slide, data.bullets, pal, { x: MARGIN_L + 0.1, y: 2.5, w: 7.5, h: 4.2 });

  // Highlights if present
  if (data.highlights?.length) {
    addHighlightBoxes(slide, data.highlights, pal, { y: 5.5, boxH: 1.2 });
  }
}

// ── Layout dispatcher ────────────────────────────────────────────────────────

const LAYOUT_BUILDERS = {
  title_hero:      buildTitleHero,
  content_image:   buildContentImage,
  two_column:      buildTwoColumn,
  stats_bar:       buildStatsBar,
  table:           buildTable,
  timeline:        buildTimeline,
  quote_highlight: buildQuoteHighlight,
  closing_cta:     buildClosingCta,
};

function buildSlide(pptx, slideData, slideIdx, pal) {
  const slide = pptx.addSlide();
  const layout = String(slideData.layout || '').toLowerCase().trim();
  const builder = LAYOUT_BUILDERS[layout] || buildDefaultContent;
  builder(pptx, slide, slideData, slideIdx, pal);
  return slide;
}

// ═══════════════════════════════════════════════════════════════════════════════
//  ROUTES
// ═══════════════════════════════════════════════════════════════════════════════

app.get('/health', (_req, res) => res.json({ status: 'ok', service: 'pptx-microservice' }));

app.post('/render', async (req, res) => {
  const { projectId, slideData, brandTokens, svgAssets } = req.body;
  if (!projectId || !slideData?.slides || !brandTokens) {
    return res.status(400).json({ error: 'projectId, slideData.slides, and brandTokens are required' });
  }

  const pal = derivePalette(brandTokens);

  const pptx = new PptxGenJS();
  pptx.layout  = 'LAYOUT_WIDE'; // 13.33" × 7.5"
  pptx.author  = 'AutoPitch Studio';
  pptx.subject = 'AI-generated pitch deck';
  pptx.company = 'AutoPitch Studio';
  pptx.lang    = 'en-US';

  for (const [slideIdx, slideInput] of slideData.slides.entries()) {
    buildSlide(pptx, slideInput, slideIdx, pal);
  }

  // ── Write file ──────────────────────────────────────────────────────────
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
