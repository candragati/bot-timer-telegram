"""Bahasa / message catalogue (Indonesian default, English on Sundays).

Ported verbatim from the legacy ``modul/kamus.py``. Every message key and
translation is preserved so behaviour matches the original bot.
"""
from __future__ import annotations

import datetime
import random
from typing import Sequence

_MESSAGES: dict[str, dict[str, Sequence[str]]] = {
            "qotd_mogok":{
                "id":   ["Silahkan reply atau forward chat yang akan di quote"],
                "en":   ["Please reply or forward a quotable chat."],
            },
            "qotd_dobel":{
                "id":   ["Dobel quote dengan ID nomor %s"],
                "en":   ["Duplicate quote with ID %s"]
            },
            "dqotd_sukses":{
                "id":   ["Berhasil di dequote"],
                "en":   ["dequote success!"],                
            },
            "dqotd_not_found":{
                "id":   ["Kok ID nya gak ada ya? Yakin udah bener?"],
                "en":   ["ID not found"],
            },
            "quote_kurang":{
                "id":   ["Silahkan tambahin dengan ID nya."],
                "en":   ["Please add it with ID"]
            },
            "quote_not_found":{
                "id":   ["ID nya gak ketemu. Mungkin sudah dihapus atau udah mentok."],
                "en":   ["ID not found"]
            },
            "quote_mogok":{
                "id":   ["Gak bisa simpen quote, liat errornya di bawah ini"],
                "en":   ["Cannot saved quote. See error below."]
            },
            "quote_simpan":{
                "id":   ["Quote disimpan dengan id %s\nuntuk lihat, ketik /qotd %s\nuntuk dequote, ketik /dqotd %s"],
                "en":   ["Quote saved with id %s\nto see quote : /qotd %s\nto dequote : /dqotd %s"]
            },
            "mogok":   {
                "id":  [
                    "Saya mogok, silahkan /start dulu.",
                    "Saya mogok, biasanya sih habis mati lampu belum di /start lagi.",
                    "Saya mogok, /start nya dipencet dulu dong.",
                    "lagi maintenance dulu, pencet /start ya"],
                "en":  ["I cant run, please /start"]
            },

            "sholat_footnote":   {
                "id":  [
                    "Berwudhu di jam sekarang, selain seger, juga bikin hati dan pikiran lebih tenang pak.",
                    "Dengan sholat tepat waktu, semoga doa kita juga semakin cepat di dengar olehNya",
                    "Alhamdulillah masih diberi kesempatan untuk beribadah, sholat yuk",
                    "Mari tinggalkan duniawi sesaat, untuk masa depan kita di akhirat.",
                    "Istirahat dulu pak, ambil air wudhu",
                    "Sholat itu gak nyita waktu kok, cuma sebentar doang",
                    "Jangan sampai Allah berpaling sama kita karena waktu sholat aja kita gak peduli",
                    "Jangan mau ikuti bisikan setan untuk ngulur2 waktu sholat pak",
                    "'Ya Rasulullah, amalan apa yang paling utama?'\n'Shalat tepat pada waktunya'\n(HR.Bukhari)",
                    "Jagalah sholatmu, ketika ketika kau kehilangannya, kau akan kehilangan yang lainnya\n(Umar bin Khattab)",
                    "Ketahuilah, hanya dengan mengingat Allah, hati akan menjadi tentram\n(Ar-Ra'd ayat:28)",
                    "Kalau hidupmu tidak jadikan sholat sebagai penghapus dosa, maka dosa akan menghapus sholat dalam hidupmu",
                    "Yuk benahi sholat wajib, dan amalkan sholat sunnah",
                    "'dan tiadalah kehidupan di dunia ini, kecuali permainan dan kesenangan belaka.'\n(Al An'Am:32)",
                    "Perbaikilah sholatmu. Amalan yang lain akan menjadi baik\n(HR.Ath-Thabarani)",
                    "Ya Allah, sesungguhnya aku mohon kepadaMu husnul khotimah",
                    "Ya Allah, berilah hamba rezeki berupa taubat nasuhah sebelum mati",
                    "Ya Allah, yang Maha membulak-balikkan hati, tetapkanlah hatiku di atas agamaMu",
                    "Barangsiapa bertakwa kepada Allah, niscaya Dia akan mengadakan baginya jalan keluar, dan memberinya rizki dari arah yang tidak disangka-sangkanya\n(QS Ath-Thalaq:2-3)",
                    "Setiap anak Adam bersalah. Dan sebaik-baiknya orang yang bersalah adalah orang-orang yang bertaubat",
                    "Orang yang ikhlas itu seperti orang yang berjalan di atas pasir. Kita tidak mendengar suaranya, namun melihat bekasnya.\n(Ibnu Mas'ud)",
                    "Bila kau tak mau merasakan lelahnya belajar, maka kau akan menanggung pahitnya kebodohan (Imam Syafi'i)",
                    "Jangan cintai orang yg tidak mencintai Allah, kalau Allah saja ia tinggalkan, apalagi kamu (Imam Syafi'i)",
                    "Barangsiapa yang menginginkan husnul khatimah, hendaklah ia selalu bersangka baik dengan manusia (Imam Syafi'i)",
                    "Doa disaat tahajud adalah umpama panah yang tepat mengenai sasaran (Imam Syafi'i)",
                    "Ilmu itu bukan yang dihafal tetapi yang memberi manfaat (Imam Syafi'i)",
                    "Siapa yang menasehatimu secara sembunyi-sembunyi, maka ia benar-benar menasehatimu. Siapa yang menasehatimu di khalayak ramai, dia sebenarnya menghinamu (Imam Syafi'i)",
                    "Berapa banyak manusia yang masih hidup dalam kelalaian, sedangkan kain kafan sedang di tenun (Imam Syafi'i)",
                    "Jadikan akhirat dihatimu, dunia ditanganmu dan kematian dipelupuk matamu (Imam Syafi'i)",
                    "Berkatalah sekehendakmu untuk menghina kehormatanku, diamku dari orang hina adalah suatu jawaban. Bukanlah artinya aku tidak mempunyai jawaban, tetapi tidak pantas bagi singa meladeni anjing (Imam Syafi'i)",
                    "Amalan yang paling berat diamalkan Ada 3 (tiga). 1. Dermawan saat yang dimiliki sedikit. 2. Menghindari maksiat saat sunyi tiada siapa-siapa. 3. Menyampaikan kata-kata yang benar dihadapan orang diharap atau ditakuti (Imam Syafi'i)",
                    "Orang yang hebat adalah orang yang memiliki kemampuan menyembunyikan kemeralatannya, sehingga orang lain menyangka bahwa dia berkecukupan karena dia tidak pernah meminta (Imam Syafi'i)",
                    "Orang yang hebat adalah orang yang memiliki kemampuan menyembunyikan amarah, sehingga orang lain mengira bahwa ia merasa ridha (Imam Syafi'i)",
                    "Orang yang hebat adalah orang yang memiliki kemampuan menyembunyikan kesusahan, sehingga orang lain mengira bahwa ia selalu senang (Imam Syafi'i)."
                    ],
                "en":  [
                    "Don't wait for six strong men to take you to the mosque",                    
                    "Worries end when sholat begins",
                    "Ya Allah, I am lost. Bring me back to You",
                    "Alhamdulillah for everything that happens to me, happy or sad",
                    "Do not fear, I am with you, I hear and I See \n-Allah",
                    "Do not lose hope, nor be sad\n(Quran 3:139)"
                    ]
            },

            "cmd_start":   {
                "id":  ["Saya siap menghitung\npake /set <detik> <pesan> untuk timer"],
                "en":  ["Ready to count\nuse /set <second> <message> for timer"]
            },

            "cmd_help_timer":   {
                "id":  ["/set <detik> <pesan> untuk timer\n/set sholat <kota> untuk set jadwal sholat\n/repeat <durasi> <pesan> untuk timer berulang\n/agenda untuk liat timer yang belum dieksekusi\n/hapus <id> untuk hapus timer, /hapus all untuk hapus semua\n\ns atau d = untuk detik\nm = untuk menit\nh atau j = untuk jam\ncontoh: /repeat 5m minum obat"],
                "en":  ["/set <second> <message> for timer\n/set sholat <city> for set the schedule of prayers\n/repeat <duration> <message> for a repeating timer\n/agenda to see current timer\n/hapus <id> to delete a timer, /hapus all to delete all\n\ns or d = for second\nm = for minute\nh or j = for hour\nexample: /repeat 5m take medicine"]
            },

            "cmd_help":   {
                "id":  ["/help_qotd untuk bantuan mengenai quote\n/help_timer untuk bantuan mengenai timer\n/help_jadwal_sholat untuk bantuan mengenai jadwal sholat\n\ntimer: /set, /repeat (berulang), /agenda, /hapus"],
                "en":  ["/help_qotd for information about quote\n/help_timer for information about timer\n/help_jadwal_sholat for information about moslem prayer schedule\n\ntimers: /set, /repeat (recurring), /agenda, /hapus"]
            },

            "cmd_help_qotd":   {
                "id":  ["/qotd untuk simpan quote dari reply\n/sqotd untuk statistik quote\n/sqotd member, untuk top quote dari member\n/sqotd @username, untuk melihat top quote dari @username\n/rqotd untuk random quote\n/xqotd ,untuk export quote ke format .xlsx"],
                "en":  ["/qotd save quote from reply chat\n/sqotd , statistics for quote\n/sqotd member, view top quote from all member\n/sqotd @username, view top quote from @username\n/rqotd for random quote\n/xqotd ,export quote to .xlsx"]
            },

            "cmd_help_jadwal_sholat":   {
                "id":  ["/set sholat nama_kota , untuk set sholat wilayah nama_kota"],
                "en":  ["/set sholat city_name , set schedule prayer from city_name"]
            },            

            "cmd_error":   {
                "id":  ["perintah: /set <detik> <pesan>"],
                "en":  ["command: /set <second> <message>"]
            },

            "cmd_salah":   {
                "id":  ["format salah. \ns atau d = untuk detik\nm = untuk menit\nh atau j = untuk jam"],
                "en":  ["Bad command. \ns or d = for second\nm = for minute\nh or j = for hour"]
            },

            "id_ketemu":   {
                "id":  ["ketemu dengan id : %s"],
                "en":  ["find with id : %s"]
            },

            "kota_tidak_ketemu":   {
                "id":  ["kota tidak ketemu.\nCek daftar kota di %s "],
                "en":  ["city not found.\nPlease check your city ID at %s"]
            },

            "kota_ketemu_sebagian":   {
                "id":  ["kota tidak ketemu.\nmungkin maksud anda:\n- %s "],
                "en":  ["city not found.\nanother city was found:\n- %s"]
            },

            "sholat_lewat":   {
                "id":  ["-> sudah kelewat"],
                "en":  ["-> already over"]
            },

            "sholat_jadwal":   {
                "id":  ["Jadwal sholat untuk wilayah %s\ntanggal %s\n\n%s"],
                "en":  ["prayer schedule for the region of %s\ndate %s\n\n%s"]
            },

            "sholat_sudah_setting":   {
                "id":  ["jadwal sholat wilayah %s sudah di setting per hari ini"],
                "en":  ["prayer schedule for the %s area have been set today"]
            },

            "jadwal_lewat":   {
                "id":  ["Maap. Waktu sudah kelewat, kita harus move on."],
                "en":  ["Time has passed."]
            },

            "jadwal_set":   {
                "id":  ["%s <- waktu saat ini\n%s <- Timer berhasil di set"],
                "en":  ["%s <- curent time\n%s <- timer set"]
            },

            "jadwal_kosong":   {
                "id":  ["Anda tidak memiliki agenda timer"],
                "en":  ["you dont have an agenda timer"]
            },

            "jadwal_list":   {
                "id":  ["Agenda anda saat ini adalah :\n\n%s"],
                "en":  ["Your current agenda :\n\n%s"]
            },

            "sholat_teks":   {
                "id":  ["saatnya %s %s untuk wilayah %s - @%s %s"],
                "en":  ["its %s %s for the %s region - @%s %s"]
            },

            "media_simpan":{
                "id":["media berhasil di simpan dengan keyword %s"],
                "en":["saved with keyword %s"]
            },

            "media_asing":{
                "id":["Tipe Media tidak dikenal"],
                "en":["unknown media"]
            },   

            "media_kurang":{
                "id":   ["Silahkan tulis keywordnya."],
                "en":   ["Please add it with the keyword."]
            },      

            "media_kosong":{
                "id":   ["media tidak ketemu."],
                "en":   ["cannot find media"]
            },

            "media_kulgram":{
                "id":   ["Fitur /media dimatikan. Masih belum selesai membaca..."],
                "en":   ["Cannot execute /media feature. Still reading..."]
            },       
            "hapus_usage": {
                "id":   ["pakai: /hapus <id> atau /hapus all"],
                "en":   ["usage: /hapus <id> or /hapus all"],
            },
            "hapus_ok": {
                "id":   ["timer #%s berhasil dihapus"],
                "en":   ["timer #%s deleted"],
            },
            "hapus_tidak_ketemu": {
                "id":   ["timer #%s tidak ketemu (mungkin bukan milikmu)"],
                "en":   ["timer #%s not found (maybe not yours)"],
            },
            "hapus_id_invalid": {
                "id":   ["id timer harus berupa angka. pakai: /hapus <id> atau /hapus all"],
                "en":   ["timer id must be a number. usage: /hapus <id> or /hapus all"],
            },
            "hapus_semua_konfirmasi": {
                "id":   ["kamu punya %s timer. ketik /hapus all ya untuk menghapus semuanya"],
                "en":   ["you have %s timers. type /hapus all ya to delete them all"],
            },
            "hapus_semua_ok": {
                "id":   ["%s timer berhasil dihapus"],
                "en":   ["%s timers deleted"],
            },
            "repeat_set": {
                "id":   ["Timer berulang berhasil di set dengan id #%s\nselanjutnya: %s\nsetiap: %s\nuntuk stop: /hapus %s"],
                "en":   ["Repeating timer set with id #%s\nnext: %s\nevery: %s\nto stop: /hapus %s"],
            },
            "repeat_terlalu_cepat": {
                "id":   ["interval terlalu cepat, minimal %s detik"],
                "en":   ["interval too short, minimum %s seconds"],
            },
            "repeat_kosong": {
                "id":   ["pakai: /repeat <durasi> <pesan>, contoh /repeat 5m oke"],
                "en":   ["usage: /repeat <duration> <message>, e.g. /repeat 5m oke"],
            },
            "repeat_limit": {
                "id":   ["terlalu banyak timer berulang (maksimal %s). hapus dulu dengan /hapus <id>"],
                "en":   ["too many repeating timers (maximum %s). remove one with /hapus <id>"],
            },
            "repeat_label": {
                "id":   ["ulang tiap %s"],
                "en":   ["repeats every %s"],
            },
        }

_WEEKDAYS_EN = "Sun"


def kamus(teks: str) -> str:
    """Return a random localised message for ``teks``.

    The original bot speaks English on Sundays and Indonesian on every other
    day; that behaviour is preserved here.
    """
    hari = datetime.datetime.now().strftime("%a")
    bahasa = "en" if hari == _WEEKDAYS_EN else "id"
    return random.choice(_MESSAGES[teks][bahasa])
