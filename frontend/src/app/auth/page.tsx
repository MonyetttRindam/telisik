"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AlertCircle, Loader2, Sparkles } from "lucide-react";

import {
  clearStoredToken,
  getStoredToken,
  isStoredTokenFresh,
  loginUser,
  registerUser,
} from "@/lib/api";

type AuthTab = "masuk" | "daftar";

function AuthFormContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialTab: AuthTab = searchParams.get("tab") === "daftar" ? "daftar" : "masuk";

  const [tab, setTab] = useState<AuthTab>(initialTab);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const paramTab = searchParams.get("tab");
    if (paramTab === "daftar" || paramTab === "masuk") {
      setTab(paramTab);
      setError(null);
    }
  }, [searchParams]);

  useEffect(() => {
    if (isStoredTokenFresh()) {
      router.replace("/dashboard");
    } else if (getStoredToken()) {
      clearStoredToken();
    }
  }, [router]);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setError(null);

    if (tab === "daftar") {
      if (name.trim().length < 2) {
        setError("Nama lengkap minimal 2 karakter.");
        return;
      }
      if (password.length < 8) {
        setError("Kata sandi minimal 8 karakter.");
        return;
      }
    }

    setSubmitting(true);
    try {
      if (tab === "masuk") {
        await loginUser({ email: email.trim(), password });
      } else {
        await registerUser({ name: name.trim(), email: email.trim(), password });
      }
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Terjadi kesalahan saat autentikasi.");
    } finally {
      setSubmitting(false);
    }
  };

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

          <nav className="flex items-center gap-5 text-sm text-slate-600">
            <Link href="/#fitur" className="hidden hover:text-slate-900 sm:inline">
              Fitur
            </Link>
            <Link href="/#cara-kerja" className="hidden hover:text-slate-900 sm:inline">
              Cara kerja
            </Link>
            <button
              type="button"
              onClick={() => {
                setTab("masuk");
                setError(null);
              }}
              className={`rounded-lg px-3.5 py-1.5 font-medium transition ${
                tab === "masuk"
                  ? "border border-slate-300 bg-slate-100 text-slate-900"
                  : "border border-slate-200 text-slate-700 hover:bg-slate-100"
              }`}
            >
              Masuk
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("daftar");
                setError(null);
              }}
              className="rounded-lg bg-slate-900 px-3.5 py-1.5 font-medium text-white hover:bg-slate-800"
            >
              Daftar
            </button>
          </nav>
        </div>
      </header>

      <main className="flex min-h-[calc(100vh-73px)] items-center justify-center px-6 py-12">
        <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-7 shadow-sm">
          {/* Segmented tabs sesuai Wireframe 2 */}
          <div className="grid grid-cols-2 rounded-xl border border-slate-200 bg-slate-50 p-1">
            <button
              type="button"
              onClick={() => {
                setTab("masuk");
                setError(null);
              }}
              className={`rounded-lg py-2 text-sm font-semibold transition ${
                tab === "masuk"
                  ? "bg-slate-900 text-white shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Masuk
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("daftar");
                setError(null);
              }}
              className={`rounded-lg py-2 text-sm font-semibold transition ${
                tab === "daftar"
                  ? "bg-slate-900 text-white shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Daftar
            </button>
          </div>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            {tab === "daftar" && (
              <div>
                <label
                  htmlFor="name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Nama lengkap
                </label>
                <input
                  id="name"
                  type="text"
                  required
                  maxLength={100}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Contoh: Abil Khoiri"
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="email"
                className="block text-sm font-medium text-slate-700"
              >
                Email
              </label>
              <input
                id="email"
                type="email"
                required
                maxLength={255}
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="nama@email.com"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
              />
            </div>

            <div>
              <label
                htmlFor="password"
                className="block text-sm font-medium text-slate-700"
              >
                Kata sandi
              </label>
              <input
                id="password"
                type="password"
                required
                maxLength={128}
                autoComplete={tab === "masuk" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={tab === "daftar" ? "Minimal 8 karakter" : "••••••••"}
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
              />
            </div>

            {error && (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-xs leading-relaxed text-rose-800"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span>{error}</span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              {tab === "masuk" ? "Masuk" : "Buat akun"}
            </button>
          </form>

          <p className="mt-5 text-center text-xs text-slate-500">
            {tab === "masuk" ? (
              <>
                Belum punya akun?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setTab("daftar");
                    setError(null);
                  }}
                  className="font-semibold text-slate-900 underline underline-offset-2"
                >
                  Daftar di sini
                </button>
              </>
            ) : (
              <>
                Sudah punya akun?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setTab("masuk");
                    setError(null);
                  }}
                  className="font-semibold text-slate-900 underline underline-offset-2"
                >
                  Masuk di sini
                </button>
              </>
            )}
          </p>
        </div>
      </main>
    </div>
  );
}

export default function AuthPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">
          Memuat halaman autentikasi...
        </div>
      }
    >
      <AuthFormContent />
    </Suspense>
  );
}
