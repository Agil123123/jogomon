'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import {
  apiCreateTenant, apiImpersonateTenant, apiListPlans, apiListTenants,
  apiPatchTenant, apiResetTenantAdminPassword, apiSuperAdminAudit,
  type SaasPlan, type SaasTenant, type SuperAdminAuditRow,
} from '@/lib/api';

const STATUSES = ['trial', 'active', 'past_due', 'read_only', 'suspended', 'cancelled'];
const inputCls = 'w-full rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-text-primary';
const labelCls = 'mb-1 block text-xs font-medium text-text-muted';

export default function SuperAdminPage() {
  const { isAuthenticated, hasHydrated, hydrate, user, login } = useAuthStore();
  const router = useRouter();
  const [tenants, setTenants] = useState<SaasTenant[]>([]);
  const [plans, setPlans] = useState<SaasPlan[]>([]);
  const [audit, setAudit] = useState<SuperAdminAuditRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    name: '', slug: '', plan: 'Starter', admin_email: '',
    admin_username: 'admin', admin_password: '', trial_days: 14,
  });

  useEffect(() => { hydrate(); }, [hydrate]);
  useEffect(() => {
    if (hasHydrated && !isAuthenticated) router.push('/login');
  }, [hasHydrated, isAuthenticated, router]);

  const reload = useCallback(async () => {
    const [t, p, a] = await Promise.all([
      apiListTenants(), apiListPlans(), apiSuperAdminAudit(50),
    ]);
    setTenants(t); setPlans(p); setAudit(a);
  }, []);

  useEffect(() => {
    if (user?.role !== 'super_admin') return;
    reload().catch((e) => setError(e instanceof Error ? e.message : 'Gagal memuat panel'));
  }, [user?.role, reload]);

  if (!hasHydrated || !isAuthenticated) return null;
  if (user?.role !== 'super_admin') {
    return (
      <MainLayout>
        <div className="rounded-lg border border-border bg-surface-1 p-6 text-sm text-text-secondary">
          Panel tenant hanya untuk super admin platform.
        </div>
      </MainLayout>
    );
  }

  const run = async (fn: () => Promise<string>) => {
    setBusy(true); setError(null); setNotice(null);
    try {
      setNotice(await fn());
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Aksi gagal');
    } finally {
      setBusy(false);
    }
  };

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    run(async () => {
      const t = await apiCreateTenant(form);
      setForm({ ...form, name: '', slug: '', admin_email: '', admin_password: '' });
      return `Tenant ${t.slug} dibuat (trial). Admin login pakai email ${form.admin_email}.`;
    });
  };

  const impersonate = (t: SaasTenant) => {
    if (!window.confirm(`Masuk sebagai admin tenant ${t.slug}? Sesi super admin Anda diganti maks 15 menit.`)) return;
    run(async () => {
      const res = await apiImpersonateTenant(t.id);
      login(res.user);
      router.push('/');
      return `Mode support tenant ${t.slug} aktif.`;
    });
  };

  const resetPassword = (t: SaasTenant) => {
    const password = window.prompt(`Password baru admin tenant ${t.slug} (min 8 karakter):`);
    if (!password) return;
    run(async () => (await apiResetTenantAdminPassword(t.id, password)).message);
  };

  return (
    <MainLayout>
      <div className="space-y-6">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-text-primary">Panel Tenant</h1>
          <p className="mt-0.5 text-sm text-text-muted">
            Kelola pelanggan SaaS: buat tenant, status, plan, reset password, login-as support. Semua aksi tercatat di audit.
          </p>
        </div>
        {error && <div className="rounded-md border border-noc-rose/50 bg-noc-rose/10 px-4 py-2 text-sm text-noc-rose" role="alert">{error}</div>}
        {notice && <div className="rounded-md border border-noc-emerald/50 bg-noc-emerald/10 px-4 py-2 text-sm text-noc-emerald" role="status">{notice}</div>}

        <section className="rounded-lg border border-border bg-surface-1 p-4">
          <h2 className="mb-3 text-sm font-bold text-text-primary">Buat tenant baru</h2>
          <form onSubmit={create} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div><label className={labelCls}>Nama ISP</label>
              <input className={inputCls} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div><label className={labelCls}>Slug</label>
              <input className={inputCls} required placeholder="isp-contoh" value={form.slug} onChange={(e) => setForm({ ...form, slug: e.target.value })} /></div>
            <div><label className={labelCls}>Plan</label>
              <select className={inputCls} value={form.plan} onChange={(e) => setForm({ ...form, plan: e.target.value })}>
                {plans.map((p) => <option key={p.id} value={p.name}>{p.name} — Rp{p.price_monthly_idr.toLocaleString('id-ID')}/bln</option>)}
              </select></div>
            <div><label className={labelCls}>Trial (hari)</label>
              <input className={inputCls} type="number" min={0} max={365} value={form.trial_days}
                onChange={(e) => setForm({ ...form, trial_days: Number(e.target.value) })} /></div>
            <div><label className={labelCls}>Email admin</label>
              <input className={inputCls} type="email" required value={form.admin_email} onChange={(e) => setForm({ ...form, admin_email: e.target.value })} /></div>
            <div><label className={labelCls}>Username admin</label>
              <input className={inputCls} required value={form.admin_username} onChange={(e) => setForm({ ...form, admin_username: e.target.value })} /></div>
            <div><label className={labelCls}>Password awal admin</label>
              <input className={inputCls} type="password" required minLength={8} value={form.admin_password} onChange={(e) => setForm({ ...form, admin_password: e.target.value })} /></div>
            <div className="flex items-end">
              <button type="submit" disabled={busy} className="rounded-md bg-noc-cyan px-4 py-2 text-sm font-semibold text-black disabled:opacity-50">
                Buat tenant
              </button>
            </div>
          </form>
        </section>

        <section className="overflow-x-auto rounded-lg border border-border bg-surface-1">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border text-xs uppercase tracking-wider text-text-muted">
                <th className="px-4 py-3">Tenant</th><th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Plan</th><th className="px-4 py-3">OLT / ONU / User</th>
                <th className="px-4 py-3">Dibuat</th><th className="px-4 py-3">Aksi</th>
              </tr>
            </thead>
            <tbody>
              {tenants.map((t) => (
                <tr key={t.id} className="border-b border-border/50">
                  <td className="px-4 py-3">
                    <div className="font-semibold text-text-primary">{t.name}</div>
                    <div className="font-mono text-xs text-text-muted">{t.slug}</div>
                  </td>
                  <td className="px-4 py-3">
                    <select className={inputCls} value={t.status} disabled={busy}
                      onChange={(e) => run(async () => { await apiPatchTenant(t.id, { status: e.target.value }); return `Status ${t.slug} → ${e.target.value}`; })}>
                      {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </td>
                  <td className="px-4 py-3">
                    <select className={inputCls} value={t.plan || ''} disabled={busy}
                      onChange={(e) => run(async () => { await apiPatchTenant(t.id, { plan: e.target.value }); return `Plan ${t.slug} → ${e.target.value}`; })}>
                      {plans.map((p) => <option key={p.id} value={p.name}>{p.name}</option>)}
                    </select>
                  </td>
                  <td className="px-4 py-3 text-text-secondary">{t.olt_count} / {t.onu_count} / {t.user_count}</td>
                  <td className="px-4 py-3 text-text-secondary">
                    {t.created_at ? new Date(t.created_at).toLocaleDateString('id-ID') : '-'}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex gap-2">
                      <button disabled={busy} onClick={() => impersonate(t)}
                        className="rounded-md border border-border px-3 py-1.5 text-xs font-semibold text-text-primary hover:bg-surface-2 disabled:opacity-50">
                        Login-as
                      </button>
                      <button disabled={busy} onClick={() => resetPassword(t)}
                        className="rounded-md border border-border px-3 py-1.5 text-xs font-semibold text-text-primary hover:bg-surface-2 disabled:opacity-50">
                        Reset password
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="rounded-lg border border-border bg-surface-1 p-4">
          <h2 className="mb-3 text-sm font-bold text-text-primary">Audit super-admin terakhir</h2>
          <ul className="space-y-2 text-xs text-text-secondary">
            {audit.map((a) => (
              <li key={a.id} className="flex flex-wrap gap-x-3 gap-y-1 border-b border-border/50 pb-2">
                <span className="font-mono text-text-muted">
                  {a.created_at ? new Date(a.created_at).toLocaleString('id-ID') : '-'}
                </span>
                <span className="font-semibold text-text-primary">{a.action}</span>
                <span>{a.actor_email || '-'}</span>
                <span className="font-mono">{JSON.stringify(a.detail)}</span>
              </li>
            ))}
            {audit.length === 0 && <li>Belum ada aksi tercatat.</li>}
          </ul>
        </section>
      </div>
    </MainLayout>
  );
}
