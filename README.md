# Telisik — AI Data Analyst Agent untuk EDA Otomatis

Aplikasi web multi-agent AI untuk **Exploratory Data Analysis (EDA)** otomatis berbasis Bahasa Indonesia. Dibangun untuk mata kuliah **Pemrograman Lanjut** (Teknik Komputer — Telkom University) dan ter-hosting online.

## Live Production

- **Web App (Frontend):** https://telisik-beryl.vercel.app
- **Backend API:** https://telisik-api.vercel.app
- **Swagger API Docs:** https://telisik-api.vercel.app/docs
- **Health Check:** https://telisik-api.vercel.app/api/health?check_db=true
- **Repository:** https://github.com/MonyetttRindam/telisik

---

## Fitur Utama (UC-01 s/d UC-11)

- **Autentikasi & Isolasi Akun:** Register/Login dengan password hash **Argon2** (`pwdlib`) dan **JWT Bearer** (`PyJWT`) tersimpan di tabel `users` PostgreSQL.
- **Dashboard Manajemen Sesi:** Drag-and-drop upload CSV/Excel (`.csv`, `.xlsx` hingga **20 MB**), pencarian sesi, rename, hapus sesi dengan dialog konfirmasi (ikut membersihkan file di storage), pratinjau grafik terakhir, dan panduan penggunaan.
- **Presigned Direct Upload (hingga 20 MB di Vercel):** Browser meminta *signed upload URL* (`POST /api/sessions/{id}/datasets/upload-url`), mengunggah file langsung ke **Supabase Storage** (melewati batas 4,5 MB Vercel Function), lalu memicu profiling (`POST /api/sessions/{id}/datasets/complete`).
- **Auto-Profiling Dataset (`profile_json` JSONB):** Otomatis menghitung missing value, outlier (metode IQR dengan pengecualian cerdas untuk kolom ID/nomor WA), duplikat, korelasi kuat (`|r| >= 0.7`), statistik tiap kolom, dan pratinjau 5 baris data.
- **Orkestrasi Multi-Agent LangGraph + Live SSE:**
  - **Intent Router (`chat` vs `analyze`):** Sapaan (`halo`) dan pertanyaan klarifikasi (`jelaskan lebih simpel`) dijawab langsung tanpa membuang eksekusi sandbox; pertanyaan analisis memicu alur penuh **Planner → Coder → Sandbox → Reviewer**.
  - **Cloud Sandbox Terisolasi (E2B):** Kode Python (`pandas`, `matplotlib`, `seaborn`) dieksekusi di MicroVM E2B dengan `allow_internet_access=False`, timeout 30 detik, auto-preload `df` & `load_telisik_df()` (tahan terhadap CSV titik-koma & Latin-1), dan **auto-retry perbaikan kode maks 3x**.
  - **Anti-Halusinasi Angka 2 Lapis:** `verifier.py` mencocokkan angka pada narasi Reviewer terhadap `stdout` sandbox & `profile_json` (toleransi `0,2%`), lalu memaksa revisi otomatis jika ada angka yang tidak terverifikasi.
  - **Pemilih Model Multi-Provider di UI (`GET /api/models`):** Mendukung ganti model langsung di Workspace (Gemini aktif; Groq & OpenRouter otomatis aktif saat API key diisi).
- **Mode Mentor:** Penjelasan metodologi berbahasa Indonesia (*alasan* di balik pemilihan metode statistik dan grafik) untuk belajar EDA.
- **Export Reproducible:** Unduh seluruh sesi menjadi **Jupyter Notebook (`.ipynb` v4 via `nbformat`)** siap jalan di Google Colab/Jupyter atau **Laporan PDF A4 (via `ReportLab` + `Pillow`)** sesuai 3 opsi checkbox (kode, grafik, Mode Mentor).

---

## Arsitektur & Struktur Monorepo

| Layer | Stack & Lokasi | Hosting |
| :--- | :--- | :--- |
| Frontend | Next.js 15 App Router, React 19, TypeScript, Tailwind CSS 4 (`frontend/`) | Vercel (`telisik-beryl.vercel.app`) |
| Backend & Agent | FastAPI, LangGraph, LangChain, SQLAlchemy Async, Alembic (`backend/`) | Vercel Python Fluid Compute, region `sin1` Singapore (`telisik-api.vercel.app`) |
| Code Sandbox | E2B Code Interpreter (`SANDBOX_PROVIDER=e2b`), fallback `local` | E2B Cloud MicroVM |
| Database & Storage | PostgreSQL (6 tabel ERD persis sesuai `ERD_Telisik.pdf`) & private bucket `telisik-files` | Supabase (Singapore `ap-southeast-1`) |
| LLM | Google Gemini (`gemini-3.5-flash-lite` default, plus `3.1-flash-lite`, `3.6-flash`); siap Groq & OpenRouter | Google AI Studio |

### 6 Tabel Database (ERD)
`users` → `analysis_sessions` → `datasets`, `messages` (→ `agent_steps`), `exports`.

---

## Menjalankan Secara Lokal

### 1. Backend (`http://localhost:8000`)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -c constraints.txt -e ".[local,dev]"
copy .env.example .env
# Isi DATABASE_URL, JWT_SECRET_KEY, GEMINI_API_KEY (+ E2B_API_KEY atau SANDBOX_PROVIDER=local)
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend (`http://localhost:3000`)
```powershell
cd frontend
npm ci
copy .env.local.example .env.local
npm run dev
```

### 3. Reproducible Full-Stack (1 Perintah via Docker Compose)
```powershell
# Jalankan PostgreSQL 16 + Backend (Python 3.12) + Frontend (Next.js)
docker compose up --build
```

---

## Deploy Produksi di Vercel (2 Project dari 1 Monorepo)

1. **Project 1 — Backend (`telisik-api`)**:
   - **Root Directory:** `backend` (auto-detect FastAPI via `backend/app/main.py`, `backend/vercel.json`, `backend/.python-version`).
   - **Environment Variables:** `APP_ENV=production`, `DATABASE_URL`, `DB_USE_PGBOUNCER=true`, `JWT_SECRET_KEY` (wajib acak ≥32 karakter), `STORAGE_PROVIDER=supabase`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_STORAGE_BUCKET=telisik-files`, `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-3.5-flash-lite`, `GEMINI_API_KEY`, `SANDBOX_PROVIDER=e2b`, `E2B_API_KEY`, `CORS_ORIGINS=https://telisik-beryl.vercel.app,http://localhost:3000`, `FRONTEND_URL=https://telisik-beryl.vercel.app`.
2. **Project 2 — Frontend (`telisik`)**:
   - **Root Directory:** `frontend` (auto-detect Next.js).
   - **Environment Variables:** `NEXT_PUBLIC_API_URL=https://telisik-api.vercel.app`.

---

## Pengujian & Kualitas Kode

```powershell
# Backend (automated & regression tests + Ruff lint)
cd backend
.\.venv\Scripts\ruff.exe check app tests alembic
.\.venv\Scripts\pytest.exe -v

# Frontend (TypeScript strict + ESLint + production build)
cd frontend
npm run typecheck
npm run lint
npm run build
```
