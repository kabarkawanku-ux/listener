# Listener

Pemantau mention untuk YouTube, Instagram, Facebook, Threads, X, TikTok, dan berita.

- **Versi lokal:** `python3 app.py`, atau klik dua kali `Buka Listener.command`. Tidak perlu memasang apa pun selain Python 3.9+.
- **Versi online:** GitHub Actions menarik data setiap hari pukul 05.17 WIB, mengenkripsinya, lalu menayangkannya di GitHub Pages.

## Memasang versi online

1. Buat repositori **publik** dan unggah salinan bersih kode ini, termasuk folder tersembunyi `.github`. Jangan mengunggah folder kerja lewat browser karena `.gitignore` tidak berlaku di sana. (Repositori privat memerlukan GitHub Pro untuk memakai Pages.)
2. **Settings > Pages > Source:** pilih **GitHub Actions**.
3. **Settings > Secrets and variables > Actions > New repository secret:**

| Secret | Isi | Wajib |
|---|---|---|
| `SITE_PASSWORD` | Sandi pembuka situs, minimal 16 karakter acak | Ya |
| `LISTENER_PROJECTS` | Dari aplikasi lokal: Pengaturan > **Salin untuk GitHub** | Ya |
| `YOUTUBE_API_KEY` | Kunci YouTube Data API v3 | Tidak |
| `META_ACCESS_TOKEN` | Token Instagram dan Facebook | Tidak |
| `THREADS_ACCESS_TOKEN` | Token Threads | Tidak |
| `X_BEARER_TOKEN` | Bearer Token X (berbayar) | Tidak |

4. **Actions > Tarik data > Run workflow.** Alamat situs muncul di hasil proses, biasanya `https://NAMA.github.io/REPO/`.

## Keamanan

- Alamat Pages dapat dibuka siapa saja. Isinya dienkripsi (AES-256, PBKDF2 600.000 putaran, HMAC), jadi kekuatan `SITE_PASSWORD` menentukan keamanannya. Pakai sandi acak dari pengelola sandi.
- Kunci akses hanya ada di Secrets. Jangan pernah mengunggah `.env` atau `data.db`; keduanya sudah masuk `.gitignore`.
- DM tidak ikut versi online. Untuk menyertakannya, buat *variable* `SERTAKAN_DM` berisi `ya`.
- Mengganti sandi: ubah secret, lalu jalankan workflow dengan opsi *mulai dari nol*. Data online lama dibuang.

## Batasan

- Data online disimpan di situs yang sedang tayang. Data YouTube yang tidak ditarik ulang selama 30 hari dihapus sesuai kebijakan YouTube.
- Koreksi sentimen di versi online tersimpan di browser yang dipakai, tidak tersinkron antarperangkat.
- GitHub menonaktifkan jadwal otomatis bila repositori publik tidak ada aktivitas selama 60 hari. Aktifkan lagi di tab Actions.
- Sebagian media berita mungkin menolak akses dari server GitHub.

Tes: `python3 -m unittest`
