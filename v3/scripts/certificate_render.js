#!/usr/bin/env node
/**
 * Reputation certificate renderer (Skia via @napi-rs/canvas).
 *
 * Reads one JSON object from stdin (or from a request-file argv path):
 *   {name, good, bad, tier, groups, date, avatar, out, fonts: [paths...]}
 * and writes the PNG to `out`.
 *
 * Layout: 1200x900 (4:3 landscape). Warm cream background, double antique-gold
 * border, centred avatar / name / tier, two horizontal reputation indicator
 * rows (gold star + positive count, poop emoji + negative count) and up to five
 * recent reviews. Skia shapes complex scripts and falls back per glyph across
 * the registered Noto fonts + system fontconfig fonts, so names with emoji /
 * Javanese / Arabic / CJK render instead of tofu boxes.
 */
const fs = require("fs");
const { createCanvas, GlobalFonts, loadImage } = require("@napi-rs/canvas");

const WIDTH = 1200;
const HEIGHT = 900;
const BG = "#F5F0DF";
const GOLD = "#A88919";
const DARK = "#2B2B2B";
const MAROON = "#7A1F1F";
const MUTED = "#6B6B6B";
const REVIEW_DATE = "#5A4A1F";
const STAR_FILL = "#C9991E";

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
  const families = [];
  for (const p of paths || []) {
    try {
      if (!fs.existsSync(p)) continue;
      const res = GlobalFonts.registerFromPath(p);
      const family = res && res.family ? res.family : null;
      if (family) families.push(family);
    } catch (err) {
      // a broken font file must not kill the whole certificate
      console.error(`font ${p}: ${err && err.message ? err.message : err}`);
    }
  }
  return families;
}

function star(ctx, cx, cy, radius, fill) {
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
  ctx.fillStyle = fill;
  ctx.fill();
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

  const families = registerFonts(input.fonts);
  const primary =
    families.find((f) => /noto sans$/i.test(f)) ||
    families.find((f) => /^noto sans /i.test(f)) ||
    families[0] ||
    "DejaVu Sans";
  const stack = `"${primary}", "Noto Sans Javanese", "Noto Sans Arabic", "Noto Color Emoji", "Noto Emoji", "DejaVu Sans", sans-serif`;
  const font = (size, bold = false) => `${bold ? "bold " : ""}${size}px ${stack}`;
  const ARABIC_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;
  const JAVANESE_RE = /[\uA980-\uA9DF]/;
  const stackFor = (text) => {
    const families = [];
    if (ARABIC_RE.test(text)) families.push('"Noto Sans Arabic"');
    if (JAVANESE_RE.test(text)) families.push('"Noto Sans Javanese"');
    families.push(`"${primary}"`, '"Noto Sans Arabic"', '"Noto Sans Javanese"', '"Noto Color Emoji"', '"Noto Emoji"', '"DejaVu Sans"', "sans-serif");
    return families.join(", ");
  };
  const fontFor = (text, size, bold = false) => `${bold ? "bold " : ""}${size}px ${stackFor(text)}`;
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
  const setRunFont = (run, size, bold) => {
    // explicit colour-emoji font for emoji runs: the fontconfig fallback picks
    // the outline Noto Emoji for some codepoints even when colour is available
    ctx.font = run.emoji
      ? `${size}px "Noto Color Emoji", "Noto Emoji", sans-serif`
      : fontFor(run.text, size, bold);
  };
  const measureRuns = (runs, size, bold) => {
    let total = 0;
    for (const run of runs) {
      setRunFont(run, size, bold);
      total += ctx.measureText(run.text).width;
    }
    return total;
  };
  const drawRuns = (runs, x, y, size, color, bold) => {
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    let cursor = x;
    for (const run of runs) {
      setRunFont(run, size, bold);
      ctx.fillText(run.text, cursor, y);
      cursor += ctx.measureText(run.text).width;
    }
    return cursor;
  };

  const canvas = createCanvas(WIDTH, HEIGHT);
  const ctx = canvas.getContext("2d");

  // ---- background + double antique-gold border ------------------------------
  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  ctx.strokeStyle = GOLD;
  ctx.lineWidth = 3;
  ctx.strokeRect(24, 24, WIDTH - 48, HEIGHT - 48);
  ctx.lineWidth = 1.5;
  ctx.strokeRect(40, 40, WIDTH - 80, HEIGHT - 80);

  const center = (text, y, size, fill = DARK, bold = false) => {
    ctx.font = font(size, bold);
    ctx.fillStyle = fill;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(text, WIDTH / 2, y);
  };
  const spacedCenter = (text, y, size, fill, bold, spacing) => {
    ctx.font = font(size, bold);
    ctx.fillStyle = fill;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    const chars = Array.from(text);
    const widths = chars.map((ch) => ctx.measureText(ch).width);
    const total = widths.reduce((a, b) => a + b, 0) + spacing * Math.max(0, chars.length - 1);
    let x = WIDTH / 2 - total / 2;
    chars.forEach((ch, i) => {
      ctx.fillText(ch, x, y);
      x += widths[i] + spacing;
    });
    return total;
  };

  // ---- heading ---------------------------------------------------------------
  spacedCenter("SERTIFIKAT", 122, 68, GOLD, true, 10);
  spacedCenter("REPUTASI MEMBER", 160, 22, GOLD, true, 5);

  // ---- avatar (circular, gold ring; initial placeholder when no photo) ------
  const cx = WIDTH / 2;
  const cy = 244;
  const radius = 66;
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.closePath();
  ctx.clip();
  ctx.fillStyle = "#EFE6CC";
  ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);
  let drewPhoto = false;
  if (input.avatar && fs.existsSync(input.avatar)) {
    try {
      const img = await loadImage(input.avatar);
      const side = Math.min(img.width, img.height);
      const sx = (img.width - side) / 2;
      const sy = (img.height - side) / 2;
      ctx.drawImage(img, sx, sy, side, side, cx - radius, cy - radius, radius * 2, radius * 2);
      drewPhoto = true;
    } catch (err) {
      console.error(`avatar: ${err && err.message ? err.message : err}`);
    }
  }
  if (!drewPhoto) {
    const initial = Array.from(name.trim())[0] || "?";
    ctx.font = fontFor(initial, 62, true);
    ctx.fillStyle = "#B08A1E";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(initial.toUpperCase(), cx, cy + 2);
  }
  ctx.restore();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.strokeStyle = GOLD;
  ctx.lineWidth = 4;
  ctx.stroke();

  // ---- recipient ------------------------------------------------------------
  center("Diberikan kepada", 348, 21, DARK);

  let nameSize = 56;
  const maxNameWidth = 920;
  while (nameSize > 22 && measureRuns(richRuns(name), nameSize, true) > maxNameWidth) nameSize -= 2;
  const nameRuns = richRuns(name);
  const nameWidth = measureRuns(nameRuns, nameSize, true);
  drawRuns(nameRuns, WIDTH / 2 - nameWidth / 2, 404, nameSize, DARK, true);

  ctx.strokeStyle = GOLD;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(WIDTH / 2 - 260, 442);
  ctx.lineTo(WIDTH / 2 + 260, 442);
  ctx.stroke();

  // ---- reputation title (maroon, uppercase, bold) ---------------------------
  const tierText = tier.toUpperCase();
  let tierSize = 36;
  while (tierSize > 20) {
    ctx.font = font(tierSize, true);
    if (ctx.measureText(tierText).width <= 920) break;
    tierSize -= 2;
  }
  center(tierText, 490, tierSize, MAROON, true);

  // ---- reputation indicators (gold star + count, poop emoji + count) --------
  // Rows share one label column so the icons line up vertically.
  const indicatorRows = [];
  if (good > 0) indicatorRows.push({ kind: "good", label: `+${good}` });
  if (bad > 0) indicatorRows.push({ kind: "bad", label: `-${bad}` });
  if (indicatorRows.length) {
    const iconWidth = 34;
    const gap = 14;
    ctx.font = font(28, true);
    const labelWidth = Math.max(...indicatorRows.map((row) => ctx.measureText(row.label).width));
    const startX = WIDTH / 2 - (iconWidth + gap + labelWidth) / 2;
    indicatorRows.forEach((row, index) => {
      const rowY = 534 + index * 42;
      if (row.kind === "good") {
        star(ctx, startX + iconWidth / 2, rowY, 16, STAR_FILL);
      } else {
        ctx.font = `32px "Noto Color Emoji", "Noto Emoji", sans-serif`;
        ctx.fillStyle = DARK;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("💩", startX + iconWidth / 2, rowY + 1);
      }
      ctx.font = font(28, true);
      ctx.fillStyle = DARK;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(row.label, startX + iconWidth + gap, rowY + 1);
      ctx.textBaseline = "alphabetic";
    });
  }

  // ---- reviews (max 5) ------------------------------------------------------
  spacedCenter("Review terakhir", 632, 22, GOLD, true, 1);
  if (reviews.length) {
    const dateColumn = 112;
    const iconColumn = 26;
    const maxBlock = WIDTH - 220;
    const giverLabel = (review) => {
      let giver = String(review.from || "").trim();
      if (giver.length > 20) giver = giver.slice(0, 19).trimEnd() + "…";
      return giver;
    };
    const commentLabel = (review) => String(review.alasan || "").trim().replace(/\s+/g, " ");
    // centre the list as a block: measure every row first, cap the block width
    const rowWidths = reviews.map((review) => {
      const giver = giverLabel(review);
      const giverWidth = giver
        ? measureRuns(richRuns(giver), 16, true) + measureRuns(richRuns(": "), 16, true)
        : 0;
      return dateColumn + iconColumn + giverWidth + measureRuns(richRuns(commentLabel(review)), 16, false);
    });
    const blockWidth = Math.min(maxBlock, Math.max(...rowWidths));
    const left = (WIDTH - blockWidth) / 2;
    const maxRight = left + blockWidth;
    reviews.forEach((review, index) => {
      const y = 662 + index * 28;
      const positive = review.kind === "good";
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      const dateText = String(review.date || "").trim();
      if (dateText) {
        ctx.font = fontFor(dateText, 14, true);
        ctx.fillStyle = REVIEW_DATE;
        ctx.fillText(dateText, left, y);
      }
      let x = left + dateColumn;
      if (positive) {
        star(ctx, x + 8, y - 5, 7.5, STAR_FILL);
        x += iconColumn;
      } else {
        ctx.font = `18px "Noto Color Emoji", "Noto Emoji", sans-serif`;
        ctx.fillStyle = DARK;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("💩", x + 9, y - 5);
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        x += iconColumn;
      }
      const giver = giverLabel(review);
      if (giver) {
        // draw the colon separately: a whole "name: " string lets an RTL name
        // pull the colon to the left of the name
        x = drawRuns(richRuns(giver), x, y, 16, DARK, true);
        ctx.font = fontFor(": ", 16, true);
        ctx.fillStyle = DARK;
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        ctx.fillText(": ", x, y);
        x += ctx.measureText(": ").width;
      }
      const rawText = commentLabel(review);
      let chars = Array.from(rawText);
      let text = rawText;
      while (chars.length && x + measureRuns(richRuns(text), 16, false) > maxRight) {
        chars = chars.slice(0, -1);
        text = chars.join("");
      }
      if (text !== rawText && text) {
        text = Array.from(text.trimEnd()).slice(0, -1).join("").trimEnd() + "…";
      }
      drawRuns(richRuns(text), x, y, 16, positive ? DARK : "#3F3F3F", false);
    });
  } else {
    center("Belum ada review", 670, 18, MUTED);
  }

  // ---- footer ---------------------------------------------------------------
  center(`${date} · lintas grup · ${groups} grup`, 806, 18, MUTED);
  center("SrabatSrobot", 832, 20, GOLD, true);

  fs.writeFileSync(input.out, canvas.toBuffer("image/png"));
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
