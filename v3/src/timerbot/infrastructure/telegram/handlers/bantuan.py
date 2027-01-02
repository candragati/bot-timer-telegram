"""Rich-message help commands (Bot API 10.1 ``sendRichMessage``).

``/help`` lists every registered command grouped by feature; the three focused
help commands (``/help_timer``, ``/help_qotd``, ``/help_jadwal_sholat``) return
the detail for that feature. If the server rejects ``sendRichMessage`` the same
Markdown is sent as a plain reply so the help is never lost.
"""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from timerbot.infrastructure.telegram.rich import send_rich

HELP_MARKDOWN = """**🤖 SrabatSrobot — daftar perintah**

> Bantuan khusus: `/help_timer` · `/help_qotd` · `/help_jadwal_sholat`

**⏱ Timer**

| Perintah | Fungsi |
|:---|:---|
| `/set <durasi> <pesan>` | Timer sekali jalan. Durasi: `10` (detik), `10s`/`10d`, `5m`, `2h`/`2j`, `01:02:03`, atau `YYYY-MM-DD HH:MM:SS` |
| `/set sholat <kota>` | Jadwalkan pengingat sholat hari ini (imsak, terbit, dzuhur/jumat, ashar, maghrib, isya, tahajud) |
| `/repeat <durasi> <pesan>` | Timer berulang, minimal 5 detik, maksimal 10 aktif per user per chat |
| `/hitung <detik> <pesan>` | Timer dengan jumlah detik mentah |
| `/agenda` | Daftar timer aktif beserta id |
| `/hapus <id>` · `/hapus all` | Hapus satu timer milikmu, atau semua timer milikmu |

**💬 Quote of the Day**

| Perintah | Fungsi |
|:---|:---|
| `/qotd` | Reply pesan → simpan quote |
| `/qotd <id>` | Tampilkan quote berdasarkan id |
| `/xqotd` | Export semua quote ke `.xlsx` (dikirim lewat PM) |
| `/sqotd [member / @username]` | Statistik quote, top member, atau user tertentu |
| `/rqotd` | Quote random |
| `/dqotd <id>` | Hapus (sembunyikan) quote |

**🖼 Media tersimpan**

| Perintah | Fungsi |
|:---|:---|
| `/smedia <keyword>` | Reply media → simpan di bawah keyword |
| `/media <keyword>` | Kirim ulang media tersimpan |
| `/rmedia` | Kirim media random |
| `/xmedia` | Download semua preview ke folder static |

**📝 Rekam chat**

| Perintah | Fungsi |
|:---|:---|
| `/baca` | Reply pesan awal → mulai merekam chat (maks 100 chat) |
| `/tulis` | Selesai merekam → kirim PDF |
| `/judul <teks>` | Set judul laporan rekaman |

**👤 Profil, AFK & reputasi**

| Perintah | Fungsi |
|:---|:---|
| `/setbio <teks>` | Reply member → set bio-nya |
| `/bio` | Reply member → lihat bio + reputasi |
| `/setme <teks>` | Set info `/me` kamu sendiri |
| `/me` | Lihat info `/me` kamu |
| `/afk <alasan>` | Tandai AFK (auto-reply saat di-mention/reply, sticker saat kembali) |
| `/rg <alasan>` | Reply member → beri reputasi bagus |
| `/rb <alasan>` | Reply member → beri reputasi jelek |
| `/sertifikat [@user]` | Reply/mention member → sertifikat reputasi lintas grup (PNG) |

**🆕 New member (ASL)**

| Perintah | Fungsi |
|:---|:---|
| `/lupaumur` | Ingatkan umur yang pernah kamu klaim |
| `/setumur <umur>` | Set umur kamu manual |

Prompt ASL 10 menit (dengan ban timer) jalan otomatis saat member baru join bila `/setting asl` aktif.

**⚙️ Setting grup (admin)**

| Perintah | Fungsi |
|:---|:---|
| `/setting asl ON/OFF/UMUR` | Aktifkan verifikasi ASL (`UMUR` = tidak pakai batas umur ketat) |
| `/setting ig ON/OFF` (juga `fb`, `tiktok`, `twitter`, `threads`, `youtube`, `reddit`) | Auto-download sumber itu di grup ini + `/cm` `/cyt` untuk non-sudo (default OFF) |
| `/setting` | Menu tombol interaktif (sosmed, asl, spam, nsfw, english day) |
| `/setting spam ON/OFF` | Filter spam otomatis |
| `/setting nsfw ON/OFF` | Filter NSFW (butuh `nudenet`) |
| `/setting en (Mon..Sun)` | English day; `/setting en off` untuk mematikan |
| `/spam` | Reply pesan → cek & ban kalau spam |

**ℹ️ Info**

| Perintah | Fungsi |
|:---|:---|
| `/start` | Sapaan pembuka |
| `/berita [id/en] [topik]` | Headline Google News |
| `/cor <provinsi>` | Statistik COVID |
| `/cor sub <provinsi>` | Subscribe laporan berkala |
| `/cor unsub <provinsi>` | Berhenti subscribe |
| `/corstat <provinsi>` | Grafik riwayat |
| `/status` | Uptime proses & host, memori (RSS/HWM), CPU, disk, sistem, lokasi server + flag negara — rich message |
| `/ping` | Cek latency: balas `pong` lalu edit dengan waktu elapsed (ms) |
| `/help` · `/help_timer` · `/help_qotd` · `/help_jadwal_sholat` | Bantuan |

**🛡 Admin (sudo)**

| Perintah | Fungsi |
|:---|:---|
| `/log` · `/log -cut N` · `/log -trun [file]` | Kirim log / potong log / kosongkan file log |
| `/log -show` · `/log -purge` | Daftar file log + ukuran (rich) / hapus semua file log |
| `/eval <python>` | Evaluasi Python di proses bot |
| `/bash <perintah>` | Jalankan shell command (live rich edit, output di-stream) |
| `/restart_pull` | Git pull branch aktif lalu restart (PM2 kalau `PM2_PROCESS_NAME` diset) |
| `/restart` | Restart proses lewat PM2 (`pm2 restart <PM2_PROCESS_NAME>`); tanpa itu re-exec sendiri |

**🧪 Demo fitur Bot API 10.1**

| Perintah | Fungsi |
|:---|:---|
| `/ex_rich_text` | `sendRichMessage` (Markdown) |
| `/ex_rich_html` | `sendRichMessage` (HTML) |
| `/ex_html` | `parse_mode=HTML` klasik |
| `/ex_button` | Inline keyboard + callback |
| `/ex_markup` | Markdown entities (`parse_mode`) |
| `/ex_poll` | Native poll |
| `/ex_dice` | Animasi dadu |
| `/ex_location` | Map pin |

**🧩 Legacy (opsional, ENABLE_LEGACY_COMMANDS=true)**

| Perintah | Fungsi |
|:---|:---|
| `/cm` | Download media dari link sosial media di pesan (IG/TikTok/FB/X/Reddit) |
| `/cyt <url>` | Download video YouTube (yt-dlp) — kartu metadata + tombol audio/resolusi. Butuh `pip install yt-dlp`; JS runtime (node/deno) dicek otomatis; kalau Python < 3.11 (yt-dlp terlalu tua) bot mengunduh `storage/yt-dlp` (biner `yt-dlp_linux`) sekali |
| `/cyt --cookies <url>` / reply file | Simpan cookies YouTube (Netscape `.txt`, JSON, atau `chrome-net-export-log.json`) — path disimpan di DB, file lama diganti |
| `/usmedia <keyword>` | Reply media → update file id tersimpan di keyword itu |
| `/umedia` | Kirim ulang media arsip tanpa `image_size` |
| `/itungin` | Reply foto rumus → OCR lalu selesaikan (butuh key Mathpix + Wolfram) |

> Tips: durasi `s`/`d` = detik, `m` = menit, `h`/`j` = jam. Contoh: `/set 10m minum obat`, `/repeat 1h cek pompa`, `/set sholat bandung`.
"""

HELP_TIMER_MARKDOWN = """**⏱ Bantuan Timer**

| Perintah | Contoh | Fungsi |
|:---|:---|:---|
| `/set` | `/set 30s rebus telur` | Timer sekali jalan |
| `/set` (tanggal) | `/set 2027-01-01 00:00:00 tahun baru` | Timer pada waktu tertentu |
| `/set sholat` | `/set sholat bandung` | Jadwal sholat hari ini |
| `/repeat` | `/repeat 5m minum obat` | Timer berulang (minimal 5 detik) |
| `/hitung` | `/hitung 90 cek oven` | Timer dengan detik mentah |
| `/agenda` | `/agenda` | Lihat timer aktif + id |
| `/hapus` | `/hapus 12` atau `/hapus all` | Hapus timer milikmu |

Satuan durasi: `s`/`d` = detik, `m` = menit, `h`/`j` = jam, atau format jam `HH:MM:SS`.
Timer milik orang lain tidak bisa dihapus; id ada di `/agenda`.
"""

HELP_QOTD_MARKDOWN = """**💬 Bantuan Quote of the Day**

| Perintah | Fungsi |
|:---|:---|
| `/qotd` | Reply pesan yang mau disimpan sebagai quote |
| `/qotd <id>` | Tampilkan quote dengan id tersebut |
| `/rqotd` | Quote random |
| `/sqotd` | Statistik semua quote |
| `/sqotd member` | Top quote dari member |
| `/sqotd @username` | Top quote dari user tertentu |
| `/xqotd` | Export semua quote ke `.xlsx` (dikirim lewat PM) |
| `/dqotd <id>` | Hapus (sembunyikan) quote |

Quote yang sama tidak disimpan dua kali (dilaporkan sebagai duplikat).
"""

HELP_SHOLAT_MARKDOWN = """**🕌 Bantuan Jadwal Sholat**

`/set sholat <kota>` — jadwalkan pengingat sholat hari ini untuk kotamu.

| Perintah | Fungsi |
|:---|:---|
| `/set sholat bandung` | Cari kota lalu jadwalkan semua waktu sholat yang tersisa hari ini |
| `/set sholat` (tanpa kota) | Tampilkan bantuan ini |

Yang dijadwalkan: imsak, terbit, dzuhur (jumat pada hari Jumat), ashar, maghrib, isya, dan tahajud (turunan dari terbit & maghrib).
Waktu yang sudah lewat hari ini tidak dijadwalkan; set ulang besok untuk jadwal baru.
"""


def wrap_in_tray(markdown: str, summary: str = "📖 Daftar perintah (tap untuk buka)") -> str:
    """Keep the first line as a header and fold the rest into a <details> tray.

    Rich messages parse pipe tables inside the tray as real table blocks (the
    server turns them into nested ``table`` blocks), so the tables keep working.
    """
    head, _, body = markdown.partition("\n")
    body = body.strip()
    if not body:
        return markdown
    return f"{head}\n\n<details><summary>{summary}</summary>\n\n{body}\n\n</details>"


async def _send(update: Update, context: ContextTypes.DEFAULT_TYPE, markdown: str) -> None:
    message = update.effective_message
    if message is None:
        return
    ok, _ = await send_rich(context, message.chat.id, markdown=markdown)
    if not ok:
        # Fallback: plain reply without parse_mode so help still reaches the chat.
        await message.reply_text(markdown)


async def help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/help`` — complete command list as a rich message folded into a tray."""
    await _send(update, context, wrap_in_tray(HELP_MARKDOWN))


async def help_timer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/help_timer`` — timer commands detail."""
    await _send(update, context, HELP_TIMER_MARKDOWN)


async def help_qotd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/help_qotd`` — quote commands detail."""
    await _send(update, context, HELP_QOTD_MARKDOWN)


async def help_jadwal_sholat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/help_jadwal_sholat`` — prayer schedule help."""
    await _send(update, context, HELP_SHOLAT_MARKDOWN)
