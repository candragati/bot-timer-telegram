#!/usr/bin/env node
/**
 * Reputation certificate renderer (Skia via @napi-rs/canvas).
 *
 * Reads one JSON object from stdin (or from a request-file argv path):
 *   {name, good, bad, tier, groups, date, avatar, out, fonts: [paths...]}
 * and writes the PNG to `out`.
 *
 * Layout: 1280x920 landscape, warm ivory radial background, double metallic
 * gold border with concave quarter-circle notched corners, Montserrat /
 * Playfair Display typography, circular avatar medallion, gold diamond
 * divider, two white reputation pills, a five-column review grid and a
 * three-column footer with a rosette watermark.
 */
const fs = require("fs");
const { createCanvas, GlobalFonts, loadImage } = require("@napi-rs/canvas");

const WIDTH = 1280;
const HEIGHT = 920;
const BG_CENTER = "#FDFBF6";
const BG_EDGE = "#F3EDE0";
const GOLD_OUTER = "#B89546";
const GOLD_INNER = "#C6A659";
const GOLD_LINE = "#D4C5A1";
const DARK = "#2B2B2B";
const INK = "#222222";
const MAROON = "#6F1414";
const STAR_A = "#F7D358";
const STAR_B = "#D49B1A";
const STAR_EDGE = "#C99426";
const SEAL = "#E2D5B0";
const SIGNER = "Ketua Komunitas";

function communityLabel(title) {
  const clean = String(title || "").replace(/\s+/g, " ").trim();
  const name = clean ? clean.toUpperCase() : "SRABATSROBOT";
  return name.startsWith("KOMUNITAS ") ? name : `KOMUNITAS ${name}`;
}

const SANS_FILES = {
  "Montserrat-Regular.ttf": 400,
  "Montserrat-Medium.ttf": 500,
  "Montserrat-SemiBold.ttf": 600,
  "Montserrat-Bold.ttf": 700,
  "Montserrat-ExtraBold.ttf": 800,
};

function readStdin() {
  return new Promise((resolve, reject) => {
    let data = "";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => (data += chunk));
    process.stdin.on("end", () => resolve(data));
    process.stdin.on("error", reject);
  });
}

function registerFonts(paths) {
  const state = { weights: new Set(), serif: false };
  for (const p of paths || []) {
    const base = String(p).split(/[\\/]/).pop();
    try {
      if (!fs.existsSync(p)) continue;
      if (SANS_FILES[base] !== undefined) {
        // distinct alias per weight: Skia only keeps one face per family name
        GlobalFonts.registerFromPath(p, `CertSans ${SANS_FILES[base]}`);
        state.weights.add(SANS_FILES[base]);
      } else if (base === "PlayfairDisplay-Italic.ttf") {
        GlobalFonts.registerFromPath(p, "CertSerif Italic");
        state.serif = true;
      } else {
        GlobalFonts.registerFromPath(p);
      }
    } catch (err) {
      // a broken font file must not kill the whole certificate
      console.error(`font ${p}: ${err && err.message ? err.message : err}`);
    }
  }
  return state;
}

function starPath(ctx, cx, cy, radius) {
  ctx.beginPath();
  for (let i = 0; i < 10; i++) {
    const angle = -Math.PI / 2 + (i * Math.PI) / 5;
    const r = i % 2 === 0 ? radius : radius * 0.42;
    const x = cx + r * Math.cos(angle);
    const y = cy + r * Math.sin(angle);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
}

function roundRectPath(ctx, x, y, w, h, r) {
  const radius = Math.min(r, h / 2, w / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.arc(x + w - radius, y + radius, radius, -Math.PI / 2, 0);
  ctx.lineTo(x + w, y + h - radius);
  ctx.arc(x + w - radius, y + h - radius, radius, 0, Math.PI / 2);
  ctx.lineTo(x + radius, y + h);
  ctx.arc(x + radius, y + h - radius, radius, Math.PI / 2, Math.PI);
  ctx.lineTo(x, y + radius);
  ctx.arc(x + radius, y + radius, radius, Math.PI, Math.PI * 1.5);
  ctx.closePath();
}

const graphemeSegmenter =
  typeof Intl !== "undefined" && Intl.Segmenter
    ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
    : null;
function splitGraphemes(text) {
  return graphemeSegmenter
    ? Array.from(graphemeSegmenter.segment(text), (part) => part.segment)
    : Array.from(text);
}

function drawOuterBorder(ctx, inset, radius, color, lineWidth) {
  const l = inset;
  const t = inset;
  const r = WIDTH - inset;
  const b = HEIGHT - inset;
  ctx.beginPath();
  ctx.moveTo(l + radius, t);
  ctx.lineTo(r - radius, t);
  ctx.arc(r, t, radius, Math.PI, Math.PI / 2, true);
  ctx.lineTo(r, b - radius);
  ctx.arc(r, b, radius, Math.PI * 1.5, Math.PI, true);
  ctx.lineTo(l + radius, b);
  ctx.arc(l, b, radius, 0, Math.PI / 2, false);
  ctx.lineTo(l, t + radius);
  ctx.arc(l, t, radius, Math.PI / 2, 0, true);
  ctx.closePath();
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.stroke();
}

function drawRosette(ctx, cx, cy, r, color, alpha) {
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.fillStyle = color;
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2;
    ctx.beginPath();
    ctx.arc(cx + Math.cos(a) * r * 0.82, cy + Math.sin(a) * r * 0.82, r * 0.28, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.beginPath();
  ctx.arc(cx, cy, r * 0.86, 0, Math.PI * 2);
  ctx.fill();
  // ribbon tails with swallowtail notches
  ctx.beginPath();
  ctx.moveTo(cx - r * 0.42, cy + r * 0.78);
  ctx.lineTo(cx - r * 0.52, cy + r * 1.55);
  ctx.lineTo(cx - r * 0.26, cy + r * 1.28);
  ctx.lineTo(cx - r * 0.08, cy + r * 1.55);
  ctx.lineTo(cx - r * 0.04, cy + r * 0.78);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(cx + r * 0.04, cy + r * 0.78);
  ctx.lineTo(cx + r * 0.08, cy + r * 1.55);
  ctx.lineTo(cx + r * 0.26, cy + r * 1.28);
  ctx.lineTo(cx + r * 0.52, cy + r * 1.55);
  ctx.lineTo(cx + r * 0.42, cy + r * 0.78);
  ctx.closePath();
  ctx.fill();
  // inner ring + check mark knocked back to the paper colour
  ctx.globalAlpha = alpha + 0.15;
  ctx.strokeStyle = "#F7F1E3";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.arc(cx, cy, r * 0.55, 0, Math.PI * 2);
  ctx.stroke();
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.moveTo(cx - r * 0.18, cy);
  ctx.lineTo(cx - r * 0.04, cy + r * 0.14);
  ctx.lineTo(cx + r * 0.2, cy - r * 0.14);
  ctx.stroke();
  ctx.restore();
}

async function main() {
  const argPath = process.argv[2];
  const raw = argPath ? fs.readFileSync(argPath, "utf8") : await readStdin();
  const input = JSON.parse(raw);
  const name = String(input.name || "");
  const good = Number(input.good || 0);
  const bad = Number(input.bad || 0);
  const tier = String(input.tier || "");
  const groups = Number(input.groups || 0);
  const date = String(input.date || "");
  const reviews = Array.isArray(input.reviews) ? input.reviews.slice(0, 5) : [];

  const fontState = registerFonts(input.fonts);
  const sansFamily = (weight) =>
    fontState.weights.has(weight) ? `"CertSans ${weight}"` : '"Noto Sans"';
  const sansPrefix = (weight) =>
    fontState.weights.has(weight) ? "" : weight >= 600 ? "bold " : "";
  const font = (size, weight = 400) =>
    `${sansPrefix(weight)}${size}px ${sansFamily(weight)}, "Noto Sans", "Noto Sans Javanese", "Noto Sans Arabic", "Noto Color Emoji", "Noto Emoji", "DejaVu Sans", sans-serif`;
  const serifFont = (size) =>
    `${size}px ${fontState.serif ? '"CertSerif Italic", ' : ""}"CertSans 400", "Noto Sans", serif`;
  const ARABIC_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;
  const JAVANESE_RE = /[\uA980-\uA9DF]/;
  const stackFor = (text, weight) => {
    const families = [];
    if (ARABIC_RE.test(text)) families.push('"Noto Sans Arabic"');
    if (JAVANESE_RE.test(text)) families.push('"Noto Sans Javanese"');
    families.push(
      sansFamily(weight),
      '"Noto Sans"',
      '"Noto Sans Arabic"',
      '"Noto Sans Javanese"',
      '"Noto Color Emoji"',
      '"Noto Emoji"',
      '"DejaVu Sans"',
      "sans-serif"
    );
    return families.join(", ");
  };
  const fontFor = (text, size, weight = 400) =>
    `${sansPrefix(weight)}${size}px ${stackFor(text, weight)}`;
  const EMOJI_RUN_RE = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}\u{20E3}]/u;
  const richRuns = (text) => {
    const runs = [];
    for (const ch of Array.from(text)) {
      const emoji = EMOJI_RUN_RE.test(ch);
      if (runs.length && runs[runs.length - 1].emoji === emoji) runs[runs.length - 1].text += ch;
      else runs.push({ text: ch, emoji });
    }
    return runs;
  };
  const setRunFont = (run, size, weight) => {
    // explicit colour-emoji font for emoji runs: the fontconfig fallback picks
    // the outline Noto Emoji for some codepoints even when colour is available
    ctx.font = run.emoji
      ? `${size}px "Noto Color Emoji", "Noto Emoji", sans-serif`
      : fontFor(run.text, size, weight);
  };
  const measureRuns = (runs, size, weight) => {
    let total = 0;
    for (const run of runs) {
      setRunFont(run, size, weight);
      total += ctx.measureText(run.text).width;
    }
    return total;
  };
  const drawRuns = (runs, x, y, size, color, weight) => {
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    let cursor = x;
    for (const run of runs) {
      setRunFont(run, size, weight);
      ctx.fillText(run.text, cursor, y);
      cursor += ctx.measureText(run.text).width;
    }
    return cursor;
  };
  const spacedWidth = (text, size, weight, spacing) => {
    ctx.font = font(size, weight);
    const chars = Array.from(text);
    return (
      chars.reduce((total, ch) => total + ctx.measureText(ch).width, 0) +
      spacing * Math.max(0, chars.length - 1)
    );
  };
  const drawSpaced = (text, cx, y, size, fill, weight, spacing) => {
    ctx.font = font(size, weight);
    ctx.fillStyle = fill;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    const chars = Array.from(text);
    const widths = chars.map((ch) => ctx.measureText(ch).width);
    const total = widths.reduce((a, b) => a + b, 0) + spacing * Math.max(0, chars.length - 1);
    let x = cx - total / 2;
    chars.forEach((ch, i) => {
      ctx.fillText(ch, x, y);
      x += widths[i] + spacing;
    });
    return total;
  };

  const canvas = createCanvas(WIDTH, HEIGHT);
  const ctx = canvas.getContext("2d");

  // ---- paper background (radial ivory gradient) -----------------------------
  const bg = ctx.createRadialGradient(640, 460, 0, 640, 460, 800);
  bg.addColorStop(0, BG_CENTER);
  bg.addColorStop(1, BG_EDGE);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);

  // ---- double metallic-gold border with concave notched corners -------------
  drawOuterBorder(ctx, 40, 40, GOLD_OUTER, 3);
  ctx.strokeStyle = GOLD_INNER;
  ctx.lineWidth = 1.5;
  ctx.strokeRect(50, 50, WIDTH - 100, HEIGHT - 100);

  // ---- header: metallic gradient title + wide-tracked subtitle --------------
  {
    const size = 68;
    const weight = 800;
    const spacing = 4;
    const baseline = 160;
    ctx.font = font(size, weight);
    const chars = Array.from("SERTIFIKAT");
    const widths = chars.map((ch) => ctx.measureText(ch).width);
    const total = widths.reduce((a, b) => a + b, 0) + spacing * (chars.length - 1);
    const grad = ctx.createLinearGradient(0, baseline - size * 0.76, 0, baseline + size * 0.06);
    grad.addColorStop(0, "#9E7B2F");
    grad.addColorStop(0.5, "#CFAF5E");
    grad.addColorStop(1, "#A68232");
    ctx.fillStyle = grad;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    let tx = WIDTH / 2 - total / 2;
    chars.forEach((ch, i) => {
      ctx.fillText(ch, tx, baseline);
      tx += widths[i] + spacing;
    });
  }
  drawSpaced("REPUTASI MEMBER", WIDTH / 2, 203, 24, "#2A2A2A", 400, 6);

  // ---- avatar medallion -----------------------------------------------------
  const avatarCx = WIDTH / 2;
  const avatarCy = 327;
  const photoR = 84;
  // soft drop shadow under the medallion
  ctx.save();
  ctx.shadowColor = "rgba(0, 0, 0, 0.18)";
  ctx.shadowBlur = 16;
  ctx.shadowOffsetY = 6;
  ctx.beginPath();
  ctx.arc(avatarCx, avatarCy, 99, 0, Math.PI * 2);
  ctx.fillStyle = "#EFE6CC";
  ctx.fill();
  ctx.restore();
  // photo / placeholder
  ctx.save();
  ctx.beginPath();
  ctx.arc(avatarCx, avatarCy, photoR, 0, Math.PI * 2);
  ctx.closePath();
  ctx.clip();
  ctx.fillStyle = "#EFE6CC";
  ctx.fillRect(avatarCx - photoR, avatarCy - photoR, photoR * 2, photoR * 2);
  let drewPhoto = false;
  if (input.avatar && fs.existsSync(input.avatar)) {
    try {
      const img = await loadImage(input.avatar);
      const side = Math.min(img.width, img.height);
      const sx = (img.width - side) / 2;
      const sy = (img.height - side) / 2;
      ctx.drawImage(img, sx, sy, side, side, avatarCx - photoR, avatarCy - photoR, photoR * 2, photoR * 2);
      drewPhoto = true;
    } catch (err) {
      console.error(`avatar: ${err && err.message ? err.message : err}`);
    }
  }
  if (!drewPhoto) {
    const initial = Array.from(name.trim())[0] || "?";
    ctx.font = fontFor(initial, 66, 800);
    ctx.fillStyle = "#B08A1E";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(initial.toUpperCase(), avatarCx, avatarCy + 2);
  }
  ctx.restore();
  // thick beveled gradient ring
  const ringGrad = ctx.createLinearGradient(avatarCx - 96, avatarCy - 96, avatarCx + 96, avatarCy + 96);
  ringGrad.addColorStop(0, "#E7CC86");
  ringGrad.addColorStop(0.45, "#B08B3C");
  ringGrad.addColorStop(0.7, "#D9BC72");
  ringGrad.addColorStop(1, "#8E6D2A");
  ctx.strokeStyle = ringGrad;
  ctx.lineWidth = 11;
  ctx.beginPath();
  ctx.arc(avatarCx, avatarCy, 89.5, 0, Math.PI * 2);
  ctx.stroke();
  // thin inner highlight
  ctx.strokeStyle = "rgba(255, 255, 255, 0.35)";
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.arc(avatarCx, avatarCy, 84.8, 0, Math.PI * 2);
  ctx.stroke();
  // outer thin gold ring
  ctx.strokeStyle = "#B08B3C";
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.arc(avatarCx, avatarCy, 100.25, 0, Math.PI * 2);
  ctx.stroke();

  // ---- recipient ------------------------------------------------------------
  ctx.font = serifFont(22);
  ctx.fillStyle = "#2D2D2D";
  ctx.textAlign = "center";
  ctx.textBaseline = "alphabetic";
  ctx.fillText("Diberikan kepada", WIDTH / 2, 462);

  // recipient name: uppercase ExtraBold, shrink to fit
  const nameText = name.toUpperCase();
  let nameSize = 56;
  const maxNameWidth = 1040;
  while (nameSize > 22 && measureRuns(richRuns(nameText), nameSize, 800) > maxNameWidth) nameSize -= 2;
  const nameRuns = richRuns(nameText);
  const nameWidth = measureRuns(nameRuns, nameSize, 800);
  drawRuns(nameRuns, WIDTH / 2 - nameWidth / 2, 523, nameSize, DARK, 800);

  // gold diamond divider with tapered wings
  const divY = 540;
  const wing = (dir) => {
    const grad = ctx.createLinearGradient(WIDTH / 2 + dir * 210, 0, WIDTH / 2 + dir * 16, 0);
    grad.addColorStop(0, "rgba(184, 149, 70, 0)");
    grad.addColorStop(1, "rgba(184, 149, 70, 0.95)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(WIDTH / 2 + dir * 210, divY);
    ctx.lineTo(WIDTH / 2 + dir * 16, divY - 1.6);
    ctx.lineTo(WIDTH / 2 + dir * 16, divY + 1.6);
    ctx.closePath();
    ctx.fill();
  };
  wing(-1);
  wing(1);
  ctx.fillStyle = "#B89342";
  ctx.beginPath();
  ctx.moveTo(WIDTH / 2, divY - 7);
  ctx.lineTo(WIDTH / 2 + 7, divY);
  ctx.lineTo(WIDTH / 2, divY + 7);
  ctx.lineTo(WIDTH / 2 - 7, divY);
  ctx.closePath();
  ctx.fill();

  // humorous predicate: uppercase bold maroon
  const tierText = tier.toUpperCase();
  let tierSize = 28;
  while (tierSize > 16) {
    ctx.font = font(tierSize, 700);
    if (spacedWidth(tierText, tierSize, 700, 1) <= 1040) break;
    tierSize -= 2;
  }
  drawSpaced(tierText, WIDTH / 2, 598, tierSize, MAROON, 700, 1);

  // ---- reputation pills -----------------------------------------------------
  const drawStar = (cx, cy, radius, withOutline = true) => {
    const grad = ctx.createLinearGradient(cx, cy - radius, cx, cy + radius);
    grad.addColorStop(0, STAR_A);
    grad.addColorStop(1, STAR_B);
    starPath(ctx, cx, cy, radius);
    ctx.fillStyle = grad;
    ctx.fill();
    if (withOutline) {
      ctx.lineWidth = 1;
      ctx.strokeStyle = STAR_EDGE;
      ctx.stroke();
    }
  };

  const pillFont = 18;
  const pillPadX = 28;
  const pillH = 46;
  const pillGap = 20;
  const pillIcon = 20;
  const pillIconGap = 10;
  const leftLabel = `${good.toLocaleString("en-US")} POIN POSITIF`;
  const rightLabel = `${bad.toLocaleString("en-US")} POIN NEGATIF`;
  ctx.font = font(pillFont, 700);
  const leftTextW = ctx.measureText(leftLabel).width;
  const rightTextW = ctx.measureText(rightLabel).width;
  const leftPillW = pillPadX + pillIcon + pillIconGap + leftTextW + pillPadX;
  const rightPillW = pillPadX + pillIcon + pillIconGap + rightTextW + pillPadX;
  const pillsTotal = leftPillW + pillGap + rightPillW;
  const pillTop = 622;
  const leftPillX = WIDTH / 2 - pillsTotal / 2;
  const rightPillX = leftPillX + leftPillW + pillGap;

  const drawPill = (x, w, kind, label) => {
    ctx.save();
    ctx.shadowColor = "rgba(0, 0, 0, 0.08)";
    ctx.shadowBlur = 16;
    ctx.shadowOffsetY = 6;
    ctx.fillStyle = "#FFFFFF";
    roundRectPath(ctx, x, pillTop, w, pillH, pillH / 2);
    ctx.fill();
    ctx.restore();
    ctx.strokeStyle = "rgba(0, 0, 0, 0.04)";
    ctx.lineWidth = 1;
    roundRectPath(ctx, x, pillTop, w, pillH, pillH / 2);
    ctx.stroke();
    const iconCx = x + pillPadX + pillIcon / 2;
    const iconCy = pillTop + pillH / 2;
    if (kind === "star") {
      drawStar(iconCx, iconCy, pillIcon / 2 + 1);
    } else {
      ctx.font = `${pillIcon + 2}px "Noto Color Emoji", "Noto Emoji", sans-serif`;
      ctx.fillStyle = INK;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("💩", iconCx, iconCy + 1);
    }
    ctx.font = font(pillFont, 700);
    ctx.fillStyle = INK;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x + pillPadX + pillIcon + pillIconGap, pillTop + pillH / 2 + 1);
    ctx.textBaseline = "alphabetic";
  };
  drawPill(leftPillX, leftPillW, "star", leftLabel);
  drawPill(rightPillX, rightPillW, "poop", rightLabel);

  // ---- reviews: header line + 5-column grid ---------------------------------
  const contentLeft = 100;
  const contentRight = WIDTH - 100;
  const headerText = "REVIEW TERAKHIR";
  const headerSize = 15;
  const headerSpacing = 1;
  const headerW = spacedWidth(headerText, headerSize, 700, headerSpacing);
  ctx.strokeStyle = GOLD_LINE;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(contentLeft, 698);
  ctx.lineTo(WIDTH / 2 - headerW / 2 - 14, 698);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(WIDTH / 2 + headerW / 2 + 14, 698);
  ctx.lineTo(contentRight, 698);
  ctx.stroke();
  drawSpaced(headerText, WIDTH / 2, 705, headerSize, "#1E1E1E", 700, headerSpacing);

  const colGap = 20;
  const colW = (contentRight - contentLeft - colGap * 4) / 5;
  const reviewSize = 13;
  const reviewLine = 19;
  const metaBaseline = 734;
  const bodyTop = 752;
  const spaceW = measureRuns(richRuns(" "), reviewSize, 400);

  reviews.forEach((review, index) => {
    const x = contentLeft + index * (colW + colGap);
    const positive = review.kind === "good";
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.font = font(reviewSize, 400);
    ctx.fillStyle = INK;
    let cursor = x;
    const dateText = String(review.date || "").trim();
    if (dateText) {
      ctx.fillText(dateText, cursor, metaBaseline);
      cursor += ctx.measureText(dateText).width;
      ctx.fillText(" | ", cursor, metaBaseline);
      cursor += ctx.measureText(" | ").width;
    }
    if (positive) {
      for (let i = 0; i < 5; i++) drawStar(cursor + 7 + i * 16, metaBaseline - 4, 6.5, false);
    } else {
      ctx.font = `16px "Noto Color Emoji", "Noto Emoji", sans-serif`;
      ctx.fillStyle = INK;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText("💩", cursor, metaBaseline - 4);
      ctx.textBaseline = "alphabetic";
    }

    // review body: bold "Name:" + quoted regular text, wrapped to the column
    const giver = String(review.from || "").trim();
    const reason = String(review.alasan || "").trim().replace(/\s+/g, " ");
    const tokens = [];
    if (giver) tokens.push({ text: `${giver}:`, weight: 700 });
    if (reason) {
      const words = reason.split(" ");
      words.forEach((word, wi) => {
        let token = word;
        if (wi === 0) token = `"${token}`;
        if (wi === words.length - 1) token = `${token}"`;
        tokens.push({ text: token, weight: 400 });
      });
    }
    const lines = [];
    let current = [];
    let currentW = 0;
    const flushLine = () => {
      if (current.length) {
        lines.push({ tokens: current, width: currentW });
        current = [];
        currentW = 0;
      }
    };
    const pushToken = (text, weight, width) => {
      const gap = current.length ? spaceW : 0;
      if (current.length && currentW + gap + width > colW) flushLine();
      current.push({ text, weight, width });
      currentW += (current.length > 1 ? spaceW : 0) + width;
    };
    for (const token of tokens) {
      const width = measureRuns(richRuns(token.text), reviewSize, token.weight);
      if (width <= colW) {
        pushToken(token.text, token.weight, width);
        continue;
      }
      // token wider than the column (long username / word): break it across lines
      flushLine();
      let chunk = "";
      let chunkW = 0;
      for (const part of splitGraphemes(token.text)) {
        const partW = measureRuns(richRuns(part), reviewSize, token.weight);
        if (chunk && chunkW + partW > colW) {
          lines.push({
            tokens: [{ text: chunk, weight: token.weight, width: chunkW }],
            width: chunkW,
          });
          chunk = "";
          chunkW = 0;
        }
        chunk += part;
        chunkW += partW;
      }
      if (chunk) pushToken(chunk, token.weight, chunkW);
    }
    flushLine();
    if (lines.length > 3) {
      lines.length = 3;
      const last = lines[2];
      const ellipsisW = measureRuns(richRuns("…"), reviewSize, 400);
      while (last.tokens.length && last.width + ellipsisW > colW) {
        last.tokens.pop();
        last.width = last.tokens.reduce(
          (total, token, ti) => total + (ti ? spaceW : 0) + token.width,
          0
        );
      }
      last.tokens.push({ text: "…", weight: 400, width: ellipsisW });
    }
    lines.forEach((line, li) => {
      const y = bodyTop + li * reviewLine;
      let lx = x;
      line.tokens.forEach((token, ti) => {
        if (ti > 0) lx += spaceW;
        lx = drawRuns(richRuns(token.text), lx, y, reviewSize, INK, token.weight);
      });
    });
  });
  if (!reviews.length) {
    ctx.font = font(14, 400);
    ctx.fillStyle = "#6B6B6B";
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText("Belum ada review", WIDTH / 2, 760);
  }

  // ---- footer: divider + three columns --------------------------------------
  ctx.strokeStyle = GOLD_LINE;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(contentLeft, 798);
  ctx.lineTo(contentRight, 798);
  ctx.stroke();

  // left: issue date
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  ctx.font = font(14, 400);
  ctx.fillStyle = "#2C2C2C";
  ctx.fillText("Tanggal Penerbitan:", contentLeft, 825);
  ctx.font = font(15, 700);
  ctx.fillStyle = INK;
  ctx.fillText(date, contentLeft, 846);

  // center: rosette watermark + verification text
  drawRosette(ctx, WIDTH / 2, 828, 24, SEAL, 0.5);
  ctx.textAlign = "center";
  ctx.font = font(14, 400);
  ctx.fillStyle = "#2C2C2C";
  ctx.fillText("Terverifikasi di", WIDTH / 2, 825);
  ctx.font = font(15, 700);
  ctx.fillStyle = INK;
  ctx.fillText(`Lintas ${groups} Grup Komunitas`, WIDTH / 2, 846);

  // right: community name (current group title) + signer title
  let org = communityLabel(input.community);
  let orgSize = 15;
  let orgWidth = 0;
  while (orgSize > 9) {
    ctx.font = font(orgSize, 700);
    orgWidth = ctx.measureText(org).width;
    if (orgWidth <= 520) break;
    orgSize -= 1;
  }
  ctx.font = font(orgSize, 700);
  while (org.length > 4 && ctx.measureText(org).width > 520) {
    org = org.slice(0, -2).trimEnd() + "…";
  }
  orgWidth = ctx.measureText(org).width;
  ctx.font = font(orgSize, 700);
  ctx.textAlign = "right";
  ctx.fillStyle = INK;
  ctx.fillText(org, contentRight, 825);
  ctx.font = font(14, 400);
  ctx.fillStyle = "#2C2C2C";
  ctx.textAlign = "center";
  ctx.fillText(SIGNER, contentRight - orgWidth / 2, 846);

  fs.writeFileSync(input.out, canvas.toBuffer("image/png"));
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
