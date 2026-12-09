"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, LogOut } from "lucide-react";

import { AuthError, clearStoredToken, fetchCurrentUser, getStoredToken } from "@/lib/api";

export function LandingNavActions() {
  const [loggedInName, setLoggedInName] = useState<string | null>(null);

  useEffect(() => {
    const token = getStoredToken();
    if (!token) return;

    let cancelled = false;
    fetchCurrentUser()
      .then((user) => {
        if (!cancelled) setLoggedInName(user.name);
      })
      .catch((err) => {
        if (!cancelled) {
          if (err instanceof AuthError) {
            clearStoredToken();
          }
          setLoggedInName(null);
        }
      });

    return () => {
      cancelled = true;
    };
  }, []);

  if (loggedInName) {
    return (
      <div className="flex items-center gap-3">
        <Link
          href="/dashboard"
          className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-800"
        >
          Buka Dashboard
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
        <button
          type="button"
          onClick={() => {
            clearStoredToken();
            setLoggedInName(null);
          }}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3.5 py-2 font-medium text-slate-700 hover:bg-slate-100"
          title={`Keluar dari ${loggedInName}`}
        >
          <LogOut className="h-3.5 w-3.5" />
          Keluar
        </button>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-3">
      <Link
        href="/auth?tab=masuk"
        className="rounded-lg border border-slate-300 px-4 py-2 font-medium text-slate-800 hover:bg-slate-100"
      >
        Masuk
      </Link>
      <Link
        href="/auth?tab=daftar"
        className="rounded-lg bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-800"
      >
        Daftar
      </Link>
    </div>
  );
}
