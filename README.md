# Quota Checker

Pencatat kuota AI yang tinggal di komputermu sendiri. Tanpa login,
tanpa token, tanpa scraping akun siapa pun.

## Kenapa manual? Karena memang begitu adanya

Kuota langganan konsumen — Gemini AI Plus, Muse, dan sejenisnya —
tidak dibuka lewat API publik. Jadi alat yang mengaku bisa membaca
sisa kuotamu "otomatis" pasti meminta login atau mengorek sesi
akunmu. Itu riskan dan gampang melanggar aturan layanan.

Alat ini memilih jalur yang jujur:

1. Kamu lihat sisa kuota di aplikasi resmi, atau kamu tahu sendiri
   berapa yang barusan kamu pakai.
2. Kamu catat satu baris di sini.
3. Alat ini yang menghitung sisanya, kapan ruang bebas lagi, dan
   kira-kira kapan kuotamu habis kalau ritmemu seperti sekarang.

Tidak ada jaringan. Datanya dua file di komputermu: config JSON dan
catatan JSONL.

## Mekanismenya

- **Jendela bergeser (rolling window).** Tiap layanan punya jendela,
  misalnya 5 jam atau 7 hari. Pemakaian yang sudah lebih tua dari
  jendela tidak dihitung lagi — sama seperti cara kebanyakan kuota
  AI bekerja. Alat ini juga memberi tahu kapan catatan tertuamu
  keluar jendela, alias kapan ruang pertama bebas lagi.
- **Dua cara mencatat.**
  - `add` — catat pemakaian: "barusan pakai 12".
  - `snapshot` — catat sisa persen yang kamu lihat di aplikasi
    resmi: "sisa 30%". Pemakaian sebelum snapshot dianggap sudah
    termasuk, pemakaian sesudahnya ditambahkan. Ini cara paling
    akurat untuk menyelaraskan catatanmu dengan angka resmi.
- **Laju bakar dan perkiraan habis.** Dari catatan pemakaian di
  jendela, dihitung rata-rata pemakaian per jam dan perkiraan jam
  kuota habis. Perkiraan, bukan janji — ritmemu berubah, angkanya
  ikut berubah.
- **Rencana sesi.** `plan` menjawab "dengan sisa segini, berapa sesi
  lagi yang muat?" kalau kamu tahu biaya rata-rata satu sesimu.
- **Preset siap pakai.** `init --preset jendela-5-jam`,
  `jendela-7-hari`, atau `gabungan` (bawaan). Presetnya generik —
  pola jendela yang umum dipakai kuota AI, limit 100 persen — dan
  **bukan kuota resmi layanan mana pun**. Kamu tinggal ganti nama,
  label, dan limit-nya sesuai paketmu. Lihat semua preset dengan
  `python3 quota.py presets`.
- **Pengingat snapshot basi.** Angka resmi terakhir yang kamu catat
  makin tua makin tidak bisa dipercaya, karena pemakaian di luar
  catatan (mis. dari HP) tidak ikut terhitung. Tiap layanan punya
  ambang basi (`snapshot_stale_after_hours`; preset 5 jam: 2 jam,
  preset 7 hari: 24 jam). Lewat ambang itu, `status`, `plan`, dan
  `check` menampilkan pengingat untuk mencatat snapshot baru sebelum
  mengambil keputusan sesi. Belum pernah snapshot juga diingatkan.
- **Kode keluar untuk skrip.** `check` keluar dengan 0 (aman),
  2 (waspada, lewat ambang yang kamu atur), atau 3 (habis).
  Tambahkan `--require-fresh-snapshot` dan snapshot yang basi
  menaikkan kode keluar jadi 4 — enak untuk pengingat berkala lewat
  cron: kamu hanya diingatkan saat angkanya memang sudah basi.

## Pakai

Butuh Python 3.10+. Tidak ada dependensi lain.

```bash
python3 quota.py presets              # lihat preset yang tersedia
python3 quota.py init                 # config preset gabungan
python3 quota.py init --preset jendela-5-jam   # atau satu jendela saja
# ubah quota-config.json: nama, label, limit, dan unit tiap layanan

python3 quota.py snapshot layanan-5-jam --remaining-percent 64
python3 quota.py add layanan-5-jam 12 --note "sesi generate sore"
python3 quota.py status
python3 quota.py plan layanan-5-jam --cost-per-session 15
python3 quota.py check                # untuk skrip/cron
```

Angka di preset sengaja generik (100 persen-jendela), bukan kuota
resmi layanan mana pun. Isi sesuai paketmu sendiri: kalau aplikasi
resmi menampilkan persen, pakai limit 100 dan catat persen. Kalau
menampilkan angka mutlak, pakai angka itu sebagai limit.

## Contoh alur nyata: dari snapshot sampai keputusan sesi

Siang hari kamu mau sesi generate, tapi tidak yakin kuota jendela
5 jam-mu cukup untuk berapa sesi. Alurnya begini:

```bash
# 1. Lihat sisa di aplikasi resmi: ternyata 64%. Selaraskan catatan.
python3 quota.py snapshot layanan-5-jam --remaining-percent 64

# 2. Tiap sesi selesai, catat pemakaiannya.
python3 quota.py add layanan-5-jam 12 --note "sesi generate 1"
python3 quota.py add layanan-5-jam 18 --note "sesi generate 2"

# 3. Lihat keadaan sekarang.
python3 quota.py status layanan-5-jam
```

```text
Layanan jendela 5 jam  [################--------] 66% terpakai  (aman)
  sisa      : 34 dari 100 persen-jendela
  jendela   : 5 jam bergeser (rolling)
  dasar     : snapshot+catatan
  ruang bebas berikutnya: 17 Dec 18:40 (3.7 jam lagi) (+12 persen-jendela)
  laju bakar: 30.00 persen-jendela/jam
  perkiraan habis: 17 Dec 16:08 (1.1 jam lagi)
```

Sisa 34. Satu sesimu rata-rata makan 15, jadi:

```bash
python3 quota.py plan layanan-5-jam --cost-per-session 15
# Layanan jendela 5 jam: sisa 34 persen-jendela.
# Dengan biaya 15 persen-jendela/sesi, muat 2 sesi lagi di jendela ini.
```

Keputusannya jadi jelas: jalankan 2 sesi sekarang, sesi ketiga
tunggu ruang bebas berikutnya pukul 18:40 — atau snapshot ulang
dulu kalau kamu sempat memakai layanan itu dari HP di sela-sela.

Besok paginya, sebelum sesi pertama, status akan mengingatkan
bahwa snapshot terakhir sudah basi:

```text
  pengingat: snapshot layanan-5-jam terakhir 20.0 jam lalu
  (ambang basi 2 jam). Angkanya mungkin sudah tidak akurat —
  catat snapshot baru dari aplikasi resmi sebelum mengambil
  keputusan sesi.
```

Mau diingatkan otomatis? Pasang di cron, misalnya tiap jam:

```bash
python3 quota.py check --require-fresh-snapshot || \
  echo "Catat snapshot kuota baru dulu"
```

Kode keluar 4 artinya snapshot basi; 0/2/3 tetap berarti
aman/waspada/habis seperti biasa.

Impor catatan lama dari CSV (`at,service,amount,note`):

```bash
python3 quota.py import-csv catatan-lama.csv
```

Lihat `examples/` untuk contoh config dan CSV.

## Batasannya, terus terang

- Alat ini **tidak** membaca kuota aslimu. Kalau kamu tidak mencatat,
  angkanya tidak tahu apa-apa.
- Perkiraan habis mengasumsikan ritme pemakaianmu tetap. Itu kasar,
  dan memang diberi label perkiraan.
- Jendela yang didukung adalah jendela bergeser. Kuota yang reset
  di jam tetap (mis. tengah malam) bisa didekati dengan snapshot
  berkala, tapi tidak dimodelkan persis.
- Pengingat snapshot basi hanya sebaik ambang yang kamu atur. Ia
  tidak tahu kamu memakai kuota dari perangkat lain; ia hanya tahu
  angka resmi terakhir yang kamu catat sudah tua.

## Tes

```bash
python3 -m unittest discover -s tests -v
```

## Lisensi

MIT. Lihat [LICENSE](LICENSE).

## Project kecil lainnya

Aku lagi rutin bikin project kecil dan share di sini, kalau mau
follow sangat dipersilakan: [@augustcious](https://www.threads.com/@augustcious)
