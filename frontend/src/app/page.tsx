import Link from "next/link";
import {
  ArrowRight,
  BookOpenCheck,
  Database,
  FileDown,
  MessageSquareText,
  Sparkles,
} from "lucide-react";

import { LandingNavActions } from "@/components/LandingNavActions";

const FEATURES = [
  {
    icon: Database,
    title: "Profil data otomatis",
    desc: "Deteksi tipe kolom, missing value, outlier, duplikat, dan korelasi kuat begitu dataset diunggah.",
  },
  {
    icon: MessageSquareText,
    title: "Tanya dengan bahasa natural",
    desc: "Ajukan pertanyaan analisis dalam Bahasa Indonesia tanpa perlu menulis kode Python sendiri.",
  },
  {
    icon: BookOpenCheck,
    title: "Mode Mentor",
    desc: "Penjelasan alasan di balik setiap langkah analisis agar mudah dipelajari pemula & mahasiswa.",
  },
  {
    icon: FileDown,
    title: "Export notebook dan PDF",
    desc: "Unduh sesi analisis ke Jupyter Notebook (.ipynb) yang reproducible atau laporan PDF rapi.",
  },
];

const WORKFLOW = [
  "1. Unggah dataset",
  "2. Ajukan pertanyaan",
  "3. Lihat insight dan grafik",
  "4. Export hasil",
];

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <Link href="/" className="flex items-center gap-2.5 font-semibold tracking-tight">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white">
              <Sparkles className="h-4 w-4" />
            </span>
            <span className="text-lg">Telisik</span>
          </Link>

          <nav className="flex items-center gap-6 text-sm text-slate-600">
            <a href="#fitur" className="hidden hover:text-slate-900 sm:inline">
              Fitur
            </a>
            <a href="#cara-kerja" className="hidden hover:text-slate-900 sm:inline">
              Cara kerja
            </a>
            <LandingNavActions />
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-16">
        <section className="grid items-center gap-12 lg:grid-cols-2">
          <div>
            <span className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-600">
              Multi-Agent EDA · Planner · Coder · Reviewer
            </span>
            <h1 className="mt-5 text-4xl font-bold leading-tight tracking-tight text-slate-950 sm:text-5xl">
              Analisis data cukup dengan bertanya
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-600 sm:text-lg">
              Unggah CSV atau Excel, lalu tanyakan apa saja dalam Bahasa Indonesia. AI agent
              menulis dan menjalankan kode analisisnya di sandbox terisolasi secara transparan.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link
                href="/dashboard"
                className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-5 py-3 text-sm font-semibold text-white hover:bg-slate-800"
              >
                Coba sekarang
                <ArrowRight className="h-4 w-4" />
              </Link>
              <a
                href="#cara-kerja"
                className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-5 py-3 text-sm font-semibold text-slate-800 hover:bg-slate-100"
              >
                Lihat cara kerja
              </a>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3 text-xs text-slate-500">
              <span className="font-mono">penjualan.csv · 1.240 baris · 8 kolom</span>
              <span className="rounded bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700">
                Sandbox aktif
              </span>
            </div>
            <div className="mt-4 space-y-3 text-xs">
              <div className="ml-auto max-w-[85%] rounded-xl bg-slate-100 px-3.5 py-2.5 text-slate-800">
                Produk apa yang paling laku tiap bulan, dan kenapa Agustus turun?
              </div>
              <div className="rounded-xl border border-slate-200 p-3">
                <div className="flex items-center gap-2">
                  <span className="rounded-full bg-slate-900 px-2 py-0.5 text-[11px] font-medium text-white">
                    Planner
                  </span>
                  <span className="text-slate-600">
                    1) Agregasi penjualan per produk/bulan · 2) Bandingkan Agustus vs Juli
                  </span>
                </div>
                <pre className="mt-2.5 overflow-x-auto rounded-lg bg-slate-950 p-2.5 text-[11px] text-slate-100">
                  {`df.groupby(["bulan", "produk"])["qty"].sum().unstack()`}
                </pre>
                <p className="mt-2 text-[11px] text-emerald-700">
                  ✓ Reviewer: Angka di insight cocok dengan hasil eksekusi kode
                </p>
              </div>
            </div>
          </div>
        </section>

        <section id="fitur" className="mt-20 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map(({ icon: Icon, title, desc }) => (
            <div
              key={title}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <Icon className="h-5 w-5 text-slate-800" />
              <h2 className="mt-3 text-sm font-semibold text-slate-900">{title}</h2>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{desc}</p>
            </div>
          ))}
        </section>

        <section id="cara-kerja" className="mt-16">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500">
            Cara kerja
          </h2>
          <div className="mt-4 grid gap-3 sm:grid-cols-4">
            {WORKFLOW.map((step) => (
              <div
                key={step}
                className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 text-center text-sm font-medium text-slate-800"
              >
                {step}
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5 text-xs text-slate-500">
          <span>© Telisik — Proyek Pemrograman Lanjut</span>
          <span>Next.js · FastAPI · LangGraph · E2B</span>
        </div>
      </footer>
    </div>
  );
}
