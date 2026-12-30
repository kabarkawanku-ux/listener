# Listener

Pemantau mention untuk YouTube, Instagram, Facebook, Threads, X, TikTok, dan berita.

- **Versi online:** GitHub Actions menarik data setiap hari pukul 05.17 WIB, mengenkripsinya, lalu menayangkannya di GitHub Pages. Proyek, kata kunci, dan akun media sosial diatur dari dalam aplikasi.
- **Versi lokal:** `python3 app.py`, atau klik dua kali `Buka Listener.command`. Tidak perlu memasang apa pun selain Python 3.9+.

## Memasang versi online

1. Buat repositori **publik** dan unggah salinan bersih kode ini, termasuk folder tersembunyi `.github`. Jangan mengunggah folder kerja lewat browser karena `.gitignore` tidak berlaku di sana. (Repositori privat memerlukan GitHub Pro untuk memakai Pages.)
2. **Settings > Pages > Source:** pilih **GitHub Actions**.
3. **Settings > Secrets and variables > Actions > New repository secret:** buat `SITE_PASSWORD`, yaitu sandi pembuka situs, minimal 16 karakter acak.
4. **Actions > Tarik data > Run workflow.** Alamat situs muncul di hasil proses, biasanya `https://NAMA.github.io/REPO/`.
5. Buka situs, masuk dengan sandi, lalu **Pengaturan > Aktifkan**. Aplikasi memandu membuat kunci GitHub untuk repositori ini saja (izin Actions dan Secrets). Setelah itu semua pengaturan dilakukan di aplikasi.

## Cara kerjanya

- Saat pengaturan disimpan, browser mengenkripsinya lalu menaruhnya di Secrets repositori ini dan menjalankan penarikan. Hasilnya muncul di aplikasi beberapa menit kemudian.
- Kunci GitHub disimpan terenkripsi di perangkat yang mengaktifkannya. Perangkat lain yang hanya punya sandi situs bisa melihat data, tetapi tidak bisa mengubah pengaturan.
- Koreksi sentimen dan mention yang disembunyikan ikut tersimpan untuk semua perangkat pada penarikan berikutnya dari perangkat itu.

Secrets yang dikelola aplikasi: `LISTENER_PROJECTS`, `YOUTUBE_API_KEY`, `META_ACCESS_TOKEN`, `THREADS_ACCESS_TOKEN`, `X_BEARER_TOKEN`.

## Keamanan

- Alamat Pages dapat dibuka siapa saja. Isinya dienkripsi (AES-256, PBKDF2 600.000 putaran, HMAC), jadi kekuatan `SITE_PASSWORD` menentukan keamanannya. Pakai sandi acak dari pengelola sandi.
- Jangan pernah mengunggah `.env` atau `data.db`; keduanya sudah masuk `.gitignore`.
- DM tidak ikut versi online. Untuk menyertakannya, buat *variable* `SERTAKAN_DM` berisi `ya`.
- Mengganti sandi: ubah secret `SITE_PASSWORD`, lalu jalankan workflow dengan opsi *mulai dari nol*. Data online lama dibuang; proyek dan akun tetap ada. Kunci GitHub perlu dimasukkan lagi di aplikasi.
- Perangkat hilang: hapus kunci GitHub-nya di github.com/settings/personal-access-tokens dan ganti sandi situs.

## Batasan

- Data online disimpan di situs yang sedang tayang. Data YouTube yang tidak ditarik ulang selama 30 hari dihapus sesuai kebijakan YouTube.
- Simpan pengaturan dari satu perangkat pada satu waktu. Bila dua perangkat menyimpan sebelum penarikan pertama selesai, yang terakhir yang berlaku.
- GitHub menonaktifkan jadwal otomatis bila repositori publik tidak ada aktivitas selama 60 hari. Tombol **Tarik data** mengaktifkannya kembali.
- Sebagian media berita mungkin menolak akses dari server GitHub.

Tes: `python3 -m unittest`
