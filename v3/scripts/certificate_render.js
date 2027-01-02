#!/usr/bin/env node
/**
 * Reputation certificate renderer (Skia via @napi-rs/canvas).
 *
 * Reads one JSON object from stdin:
 *   {name, good, bad, tier, groups, date, avatar, out, fonts: [paths...]}
 * and writes the PNG to `out`. Skia shapes complex scripts and falls back per
 * glyph across the registered Noto fonts + system fontconfig fonts, so names
 * with emoji / Javanese / Arabic / CJK render instead of tofu boxes.
 */
const fs = require("fs");
const { createCanvas, GlobalFonts, loadImage } = require("@napi-rs/canvas");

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
  const width = 960;
  const height = reviews.length ? 616 + reviews.length * 28 + 22 + 88 : 680;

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

  const canvas = createCanvas(width, height);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#f7f1df";
  ctx.fillRect(0, 0, width, height);

  const gold = "#a67c00";
  const dark = "#2b2b2b";
  const ink = "#7a1f1f";

  ctx.strokeStyle = gold;
  ctx.lineWidth = 6;
  ctx.strokeRect(16, 16, width - 32, height - 32);
  ctx.strokeStyle = "#c8a63a";
  ctx.lineWidth = 2;
  ctx.strokeRect(34, 34, width - 68, height - 68);

  const center = (text, y, size, fill = dark, bold = false) => {
    ctx.font = font(size, bold);
    ctx.fillStyle = fill;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(text, width / 2, y);
  };

  center("SERTIFIKAT", 88, 48, gold, true);
  center("REPUTASI MEMBER", 120, 20, gold, true);

  // ---- avatar (circular, gold ring; initial placeholder when no photo) ----
  const cx = width / 2;
  const cy = 198;
  const radius = 54;
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.closePath();
  ctx.clip();
  ctx.fillStyle = "#efe6cc";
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
    ctx.font = fontFor(initial, 56, true);
    ctx.fillStyle = "#b08a1e";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(initial.toUpperCase(), cx, cy + 2);
  }
  ctx.restore();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.strokeStyle = "#c8a63a";
  ctx.lineWidth = 5;
  ctx.stroke();

  center("Diberikan kepada", 284, 20, dark);

  // ---- name: shrink to fit 840 px ----
  let nameSize = 48;
  const maxNameWidth = 840;
  while (nameSize > 22) {
    if (measureRuns(richRuns(name), nameSize, true) <= maxNameWidth) break;
    nameSize -= 2;
  }
  const nameRuns = richRuns(name);
  const nameWidth = measureRuns(nameRuns, nameSize, true);
  drawRuns(nameRuns, width / 2 - nameWidth / 2, 330, nameSize, dark, true);

  ctx.strokeStyle = "#c8a63a";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(width / 2 - 270, 368);
  ctx.lineTo(width / 2 + 270, 368);
  ctx.stroke();

  center(tier.toUpperCase(), 402, 28, ink, true);

  // ---- good: gold stars · bad: poop emoji 💩 (zero rows are skipped) ----
  const rows = [];
  if (good > 0) {
    rows.push({ count: good, shown: Math.min(good, 10), color: dark, label: `+${good}`, kind: "star" });
  }
  if (bad > 0) {
    rows.push({ count: bad, shown: Math.min(bad, 10), color: "#4a4a4a", label: `-${bad}`, kind: "poop" });
  }
  rows.forEach((row, index) => {
    const y = 468 + index * 56;
    const starRadius = 15;
    const spacing = 40;
    ctx.font = font(24, true);
    const labelWidth = ctx.measureText(row.label).width;
    const starsWidth = row.shown * spacing;
    const startX = (width - (starsWidth + 10 + labelWidth)) / 2;
    for (let i = 0; i < row.shown; i++) {
      const cx = startX + i * spacing + spacing / 2;
      if (row.kind === "star") {
        star(ctx, cx, y, starRadius, "#d4a017");
      } else {
        ctx.font = `26px "Noto Color Emoji", "Noto Emoji", sans-serif`;
        ctx.fillStyle = row.color;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("💩", cx, y + 1);
      }
    }
    ctx.font = font(24, true);
    ctx.fillStyle = row.color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(row.label, startX + starsWidth + 10, y);
    ctx.textBaseline = "alphabetic";
  });

  let footerY = 596;
  if (reviews.length) {
    center("Review terakhir", 582, 18, gold, true);
    const left = 56;
    const maxRight = width - 56;
    reviews.forEach((review, index) => {
      const y = 616 + index * 28;
      const positive = review.kind === "good";
      let x = left;
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      const dateText = String(review.date || "").trim();
      if (dateText) {
        ctx.font = fontFor(dateText, 12, true);
        ctx.fillStyle = "#5a4a1f";
        ctx.fillText(dateText, x, y);
        x += ctx.measureText(dateText).width + 8;
      }
      ctx.font = `16px "Noto Emoji", "Noto Color Emoji", sans-serif`;
      ctx.fillStyle = positive ? "#d4a017" : "#4a4a4a";
      ctx.fillText(positive ? "⭐" : "💩", x, y + 1);
      x += 23;
      let giver = String(review.from || "").trim();
      if (giver.length > 20) giver = giver.slice(0, 19).trimEnd() + "…";
      const prefix = giver ? `${giver}: ` : "";
      ctx.font = fontFor(prefix, 14, true);
      ctx.fillStyle = dark;
      ctx.fillText(prefix, x, y);
      x += ctx.measureText(prefix).width;
      const rawText = String(review.alasan || "").trim().replace(/\s+/g, " ");
      let chars = Array.from(rawText);
      let text = rawText;
      while (chars.length && x + measureRuns(richRuns(text), 14, false) > maxRight) {
        chars = chars.slice(0, -1);
        text = chars.join("");
      }
      if (text !== rawText && text) {
        text = Array.from(text.trimEnd()).slice(0, -1).join("").trimEnd() + "…";
      }
      drawRuns(richRuns(text), x, y, 14, positive ? dark : "#3f3f3f", false);
    });
    footerY = 616 + reviews.length * 28 + 22;
  }
  center(`${date} · lintas grup · ${groups} grup`, footerY, 20, "#6b6b6b");
  center("SrabatSrobot", footerY + 28, 20, gold);

  fs.writeFileSync(input.out, canvas.toBuffer("image/png"));
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
