# Telisik — AI Data Analyst Agent

Aplikasi web multi-agent AI untuk Exploratory Data Analysis (EDA) otomatis berbasis Bahasa Indonesia.

## Arsitektur Monorepo

- `backend/` — FastAPI + LangGraph (Planner, Coder, Reviewer + Mode Mentor) + SandboxRunner (E2B / local fallback) + PostgreSQL (SQLAlchemy async & Alembic) + Exporter (`.ipynb` & PDF)
- `frontend/` — Next.js 15 App Router + TypeScript + Tailwind CSS 4

---

## 1. Menjalankan Secara Lokal

### Backend (`http://localhost:8000`)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[agent,export,dev]"
copy .env.example .env
```
Isi `.env` minimal dengan:
- `DATABASE_URL` (PostgreSQL lokal atau Supabase)
- `JWT_SECRET_KEY` (string acak ≥ 32 karakter)
- `GEMINI_API_KEY` (gratis dari https://aistudio.google.com/)
- `SANDBOX_PROVIDER=e2b` + `E2B_API_KEY` (gratis $100 credit dari https://e2b.dev/) — atau `SANDBOX_PROVIDER=local` untuk testing lokal tanpa E2B.

Lalu jalankan migrasi dan server:
```powershell
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend (`http://localhost:3000`)
```powershell
cd frontend
npm install
copy .env.local.example .env.local
npm run dev
```

---

## 2. Panduan Deploy Online (Supabase + Railway + Vercel)

### Langkah A — Supabase (PostgreSQL + Object Storage)
1. Buat project baru di https://supabase.com/.
2. Buka **Storage → Buckets → New bucket**, beri nama `telisik-files` (private).
3. Catat dari **Project Settings**:
   - **Database → Connection string (URI)** → gunakan sebagai `DATABASE_URL`. Jika memakai Transaction Pooler (port `6543`), set `DB_USE_PGBOUNCER=true`.
   - **API → Project URL** (`SUPABASE_URL`) dan **service_role secret** (`SUPABASE_SERVICE_ROLE_KEY`).

### Langkah B — Railway (Backend FastAPI)
1. Push repository ini ke GitHub.
2. Di https://railway.app/, klik **New Project → Deploy from GitHub repo**.
3. Di **Settings → Source**, set **Root Directory** = `backend` (Railway otomatis memakai `backend/Dockerfile` dan `backend/railway.json` serta menjalankan `alembic upgrade head` saat start).
4. Tambahkan Environment Variables di Railway:
   - `APP_ENV=production`
   - `DATABASE_URL=<URI Supabase>`
   - `DB_USE_PGBOUNCER=true` *(jika port 6543)*
   - `JWT_SECRET_KEY=<string acak aman>`
   - `STORAGE_PROVIDER=supabase`
   - `SUPABASE_URL=<URL Supabase>`
   - `SUPABASE_SERVICE_ROLE_KEY=<service_role key>`
   - `SUPABASE_STORAGE_BUCKET=telisik-files`
   - `LLM_PROVIDER=gemini` (atau `groq` / `openrouter`)
   - `LLM_MODEL=gemini-3.5-flash-lite`
   - `GEMINI_API_KEY=<key Google AI Studio>`
   - `SANDBOX_PROVIDER=e2b`
   - `E2B_API_KEY=<key E2B>`
   - `CORS_ORIGINS=https://<domain-vercel-kamu>.vercel.app`
5. Generate public domain di Railway (mis. `https://telisik-api.up.railway.app`) dan uji `GET /api/health?check_db=true`.

### Langkah C — Vercel (Frontend Next.js)
1. Di https://vercel.com/, klik **Add New Project → Import Git Repository**.
2. Set **Root Directory** = `frontend`.
3. Tambahkan Environment Variable:
   - `NEXT_PUBLIC_API_URL=https://<domain-railway-kamu>.up.railway.app`
4. Deploy → pastikan URL Vercel sudah dimasukkan ke `CORS_ORIGINS` di Railway.

---

## 3. Verifikasi & Testing

```powershell
# Backend lint & test suite
cd backend
.\.venv\Scripts\ruff.exe check app tests alembic
.\.venv\Scripts\pytest.exe -v

# Frontend typecheck & production build
cd frontend
npm run typecheck
npm run build
```
