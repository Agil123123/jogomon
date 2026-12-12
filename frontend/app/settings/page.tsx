'use client';

import React, { useEffect, useState } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import { useRouter } from 'next/navigation';
import { cn, formatDateTimeId } from '@/lib/utils';
import {
  fetchThresholds, updateThresholds,
  fetchPollingInterval, updatePollingInterval,
  fetchAutoNamingConfig, updateAutoNamingConfig, type AutoNamingConfig,
  fetchAutoApplyConfig, updateAutoApplyConfig, type AutoApplyConfig,
  createOLT, fetchOLTGroups, apiChangePassword, apiTestOltConnection,
  type OltTestProtocol, type OltTestResult,
  apiListUsers, apiCreateUser, apiDeleteUser, type AppUser,
} from '@/lib/api';
import { TelegramForm } from '@/components/settings/TelegramForm';
import type { Threshold, PollingInterval } from '@/lib/mock-data';

type Tab = 'add-olt' | 'thresholds' | 'polling' | 'telegram' | 'password' | 'users' | 'auto-naming' | 'auto-apply';

export default function SettingsPage() {
  const { isAuthenticated, hasHydrated, hydrate, user } = useAuthStore();
  const { t } = useTranslation();
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<Tab>('add-olt');

  useEffect(() => { hydrate(); }, [hydrate]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) router.push('/login');
  }, [isAuthenticated, hasHydrated, router]);

  if (!hasHydrated) {
    return (
      <MainLayout>
        <div className="flex items-center justify-center h-full min-h-[60vh]">
          <div className="w-8 h-8 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
        </div>
      </MainLayout>
    );
  }
  if (!isAuthenticated) return null;

  const isAdmin = (user?.role === 'admin' || user?.role === 'super_admin');

  return (
    <MainLayout>
      <div className="space-y-6">
        {/* Header */}
        <div>
          <h1 className="text-xl font-bold text-text-primary tracking-tight">{t.settingsTitle}</h1>
          <p className="text-sm text-text-muted mt-0.5">{t.settingsSubtitle}</p>
        </div>

        {/* Tabs */}
        <div className="flex gap-0 border-b border-white/[0.06] overflow-x-auto">
          {([
            { key: 'add-olt', label: t.tabProvisionOlt },
            { key: 'thresholds', label: t.tabThresholds },
            { key: 'polling', label: t.tabPolling },
            { key: 'telegram', label: t.tabTelegram },
            { key: 'password', label: t.tabPassword },
            { key: 'users', label: t.tabUsers },
            { key: 'auto-naming', label: t.tabAutoNaming },
            { key: 'auto-apply', label: t.tabAutoApply },
          ] as const).map((tab) => (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key)}
              className={cn('noc-tab', activeTab === tab.key && 'noc-tab-active')}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {/* Tab Content */}
        <div className="max-w-2xl">
          {activeTab === 'add-olt' && <AddOLTForm isAdmin={isAdmin} />}
          {activeTab === 'thresholds' && <ThresholdForm isAdmin={isAdmin} />}
          {activeTab === 'polling' && <PollingForm isAdmin={isAdmin} />}
          {activeTab === 'telegram' && <TelegramForm isAdmin={isAdmin} />}
          {activeTab === 'password' && <ChangePasswordForm />}
          {activeTab === 'users' && <UserManagementForm isAdmin={isAdmin} />}
          {activeTab === 'auto-naming' && <AutoNamingForm isAdmin={isAdmin} />}
          {activeTab === 'auto-apply' && <AutoApplyForm isAdmin={isAdmin} />}
        </div>
      </div>
    </MainLayout>
  );
}

// --- Change Password Form ---
function ChangePasswordForm() {
  const { t } = useTranslation();
  const { logout } = useAuthStore();
  const router = useRouter();
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);
    if (newPassword.length < 8) {
      setError(t.passwordMinLength);
      return;
    }
    if (newPassword !== confirmPassword) {
      setError(t.passwordMismatch);
      return;
    }
    if (newPassword === currentPassword) {
      setError(t.passwordSameAsOld);
      return;
    }
    setSaving(true);
    try {
      await apiChangePassword(currentPassword, newPassword);
      setSuccess(true);
      // Cookie sesi sudah dihapus server; logout lokal lalu ke /login.
      setTimeout(() => {
        logout();
        router.push('/login');
      }, 1500);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal mengubah password');
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6 max-w-md">
      <div>
        <h2 className="text-base font-semibold text-text-primary">{t.changePasswordTitle}</h2>
        <p className="text-sm text-text-muted mt-0.5">{t.changePasswordSubtitle}</p>
      </div>

      <div className="space-y-4">
        <div>
          <label className="block text-xs font-mono text-text-muted mb-1">{t.currentPassword}</label>
          <input
            className="noc-input"
            type="password"
            autoComplete="current-password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            required
          />
        </div>
        <div>
          <label className="block text-xs font-mono text-text-muted mb-1">{t.newPassword}</label>
          <input
            className="noc-input"
            type="password"
            autoComplete="new-password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
          />
          <p className="font-mono text-xs text-text-muted mt-1">{t.passwordMinLength}</p>
        </div>
        <div>
          <label className="block text-xs font-mono text-text-muted mb-1">{t.confirmPassword}</label>
          <input
            className="noc-input"
            type="password"
            autoComplete="new-password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
          />
        </div>
      </div>

      {error && (
        <div className="rounded bg-noc-rose/10 border border-noc-rose/20 px-4 py-3">
          <span className="font-mono text-xs text-noc-rose">{error}</span>
        </div>
      )}

      {success && (
        <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
          <span className="beacon beacon-online" />
          <span className="font-mono text-xs text-noc-emerald">{t.passwordChanged}</span>
        </div>
      )}

      <button type="submit" disabled={saving || success} className="btn-primary !h-10 !px-8 disabled:opacity-50">
        {saving ? t.saving : t.changePasswordTitle}
      </button>
    </form>
  );
}


// --- User Management Form (Fase 1) ---
function UserManagementForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const { user } = useAuthStore();
  const [users, setUsers] = useState<AppUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [role, setRole] = useState<'admin' | 'viewer'>('viewer');
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const reload = async () => {
    try {
      setUsers(await apiListUsers());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal memuat pengguna');
    }
  };

  useEffect(() => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    apiListUsers()
      .then((list) => { if (!cancelled) setUsers(list); })
      .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : 'Gagal memuat pengguna'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [isAdmin]);

  if (!isAdmin) {
    return <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>;
  }

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    if (!username.trim()) {
      setError(t.userUsernameRequired);
      return;
    }
    if (password.length < 8) {
      setError(t.passwordMinLength);
      return;
    }
    if (password !== confirmPassword) {
      setError(t.passwordMismatch);
      return;
    }
    setSaving(true);
    try {
      await apiCreateUser(username.trim(), password, role);
      setUsername('');
      setPassword('');
      setConfirmPassword('');
      setRole('viewer');
      setSuccess(t.userAdded);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal menambah pengguna');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (target: AppUser) => {
    if (!window.confirm(`${t.userDeleteConfirm} ${target.username}?`)) return;
    setDeletingId(target.id);
    setError(null);
    setSuccess(null);
    try {
      await apiDeleteUser(target.id);
      setSuccess(t.userDeleted);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal menghapus pengguna');
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-base font-semibold text-text-primary">{t.userManagementTitle}</h2>
        <p className="text-sm text-text-muted mt-0.5">{t.userManagementSubtitle}</p>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-12"><div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" /></div>
      ) : (
        <div className="noc-card p-6 space-y-4">
          <h3 className="label-caps text-noc-cyan mb-2">{t.userListTitle}</h3>
          {users.length === 0 ? (
            <p className="text-sm text-text-muted">—</p>
          ) : (
            <div className="space-y-2">
              {users.map((u) => (
                <div key={u.id} className="flex items-center justify-between gap-3 rounded border border-border px-3 py-2">
                  <div className="min-w-0">
                    <span className="font-mono text-sm text-text-primary">{u.username}</span>
                    {u.id === user?.id && <span className="ml-2 font-mono text-[0.6875rem] text-text-muted">{t.userYou}</span>}
                    <span className="block font-mono text-[0.6875rem] text-text-muted">
                      {t.userCreatedAt}: {new Date(u.created_at).toLocaleDateString('id-ID', { day: '2-digit', month: 'short', year: 'numeric' })}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className={cn('rounded px-2 py-0.5 font-mono text-[0.6875rem]', u.role === 'admin' ? 'bg-noc-cyan/15 text-noc-cyan' : 'bg-surface-2 text-text-secondary')}>
                      {u.role === 'super_admin' ? 'Super Admin' : u.role === 'admin' ? t.userRoleAdmin : t.userRoleViewer}
                    </span>
                    <button
                      type="button"
                      onClick={() => handleDelete(u)}
                      disabled={deletingId === u.id || u.id === user?.id}
                      className="rounded border border-noc-rose/30 px-2 py-1 font-mono text-xs text-noc-rose hover:bg-noc-rose/10 disabled:opacity-50"
                    >
                      {t.userDelete}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <form onSubmit={handleAdd} className="noc-card p-6 space-y-4">
        <h3 className="label-caps text-noc-cyan mb-2">{t.userAddTitle}</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="label-caps block mb-1.5">{t.userUsername}</label>
            <input className="noc-input" value={username} onChange={(e) => setUsername(e.target.value)} required />
          </div>
          <div>
            <label className="label-caps block mb-1.5">{t.userRole}</label>
            <select className="noc-select" value={role} onChange={(e) => setRole(e.target.value as 'admin' | 'viewer')}>
              <option value="viewer">{t.userRoleViewer}</option>
              <option value="admin">{t.userRoleAdmin}</option>
            </select>
          </div>
          <div>
            <label className="label-caps block mb-1.5">{t.newPassword}</label>
            <input className="noc-input" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            <p className="font-mono text-xs text-text-muted mt-1">{t.passwordMinLength}</p>
          </div>
          <div>
            <label className="label-caps block mb-1.5">{t.confirmPassword}</label>
            <input className="noc-input" type="password" autoComplete="new-password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} required />
          </div>
        </div>

        {error && (
          <div className="rounded bg-noc-rose/10 border border-noc-rose/20 px-4 py-3">
            <span className="font-mono text-xs text-noc-rose">{error}</span>
          </div>
        )}
        {success && (
          <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
            <span className="beacon beacon-online" />
            <span className="font-mono text-xs text-noc-emerald">{success}</span>
          </div>
        )}

        <button type="submit" disabled={saving} className="btn-primary !h-10 !px-8 disabled:opacity-50">
          {saving ? t.saving : t.userAddTitle}
        </button>
      </form>
    </div>
  );
}

// --- Add OLT Form ---
function AddOLTForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const [step, setStep] = useState(1);
  const [maxStep, setMaxStep] = useState(1);
  // Langkah 1 — info dasar
  const [name, setName] = useState('');
  // Polish #21(a): "Wajib diisi" hanya setelah field disentuh — bukan saat
  // pertama render (validasi prematur).
  const [nameTouched, setNameTouched] = useState(false);
  const [ip, setIp] = useState('');
  const [group, setGroup] = useState('');
  const [knownGroups, setKnownGroups] = useState<string[]>([]);
  // Langkah 2 — akses & tes
  const [protocol, setProtocol] = useState<OltTestProtocol>('ssh');
  const [port, setPort] = useState('22');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [snmpSupplement, setSnmpSupplement] = useState(false);
  const [snmpCommunity, setSnmpCommunity] = useState('public');
  const [snmpPort, setSnmpPort] = useState('161');
  // Langkah 3 — hasil tes
  const [testResult, setTestResult] = useState<OltTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  // Langkah 4 — simpan
  const [vendor, setVendor] = useState('HSGQ-E04MID');
  const [saving, setSaving] = useState(false);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Grup yang sudah dipakai armada dijadikan saran, bukan pilihan tertutup:
  // site baru di wilayah baru tetap bisa diisi bebas.
  useEffect(() => {
    fetchOLTGroups()
      .then(setKnownGroups)
      .catch((error) => console.error('Failed to load OLT groups:', error));
  }, []);

  const DEFAULT_PORTS: Record<OltTestProtocol, string> = { ssh: '22', telnet: '23', web: '80', snmp: '161' };
  const VENDOR_OPTIONS = [
    'HSGQ-E04MID', 'HSGQ-G02ID', 'HSGQ-JL04-L3', 'HSGQ-XE04ID', 'HSGQ-E04R',
    'C-Data-FD1604S', 'Huawei', 'ZTE', 'FiberHome', 'VSOL',
  ];
  const vendorOptions = VENDOR_OPTIONS.includes(vendor) ? VENDOR_OPTIONS : [vendor, ...VENDOR_OPTIONS];
  const STEP_LABELS = [t.wizStepBasic, t.wizStepAccess, t.wizStepResult, t.wizStepReview];

  const isValidIp = (v: string) => {
    const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(v.trim());
    return !!m && m.slice(1).every((o) => parseInt(o, 10) <= 255);
  };
  const portNum = parseInt(port, 10);
  const portValid = Number.isInteger(portNum) && portNum >= 1 && portNum <= 65535;
  const step1Valid = name.trim().length > 0 && isValidIp(ip);
  const step2Valid = portValid && (protocol === 'snmp'
    ? password.trim().length > 0
    : username.trim().length > 0 && password.length > 0);

  const goTo = (s: number) => { if (s <= maxStep) { setStep(s); setError(null); } };
  const next = (s: number) => { setMaxStep(Math.max(maxStep, s)); setStep(s); setError(null); };

  const handleProtocolChange = (p: OltTestProtocol) => {
    setProtocol(p);
    setPort(DEFAULT_PORTS[p]);
    setTestResult(null);
  };

  const handleTest = async () => {
    setTesting(true);
    setError(null);
    setTestResult(null);
    try {
      const res = await apiTestOltConnection({
        ip_address: ip.trim(),
        protocol,
        port: portNum,
        username: protocol === 'snmp' ? undefined : username.trim(),
        password,
      });
      setTestResult(res);
      if (res.vendor_hint && res.vendor_hint !== 'Tidak dikenal') setVendor(res.vendor_hint);
      next(3);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      console.error('Failed to test OLT connection:', err);
      setError(msg);
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    const payload: Record<string, unknown> = {
      name: name.trim(),
      vendor,
      group: group.trim(),
      ip_address: ip.trim(),
      ssh_enabled: false,
      telnet_enabled: false,
      web_enabled: false,
      snmp_enabled: false,
    };
    if (protocol === 'ssh') {
      payload.ssh_enabled = true;
      payload.ssh_username = username.trim();
      payload.ssh_password = password;
      payload.ssh_port = portNum;
    } else if (protocol === 'telnet') {
      // Telnet memakai kredensial SSH yang sama (model OLT).
      payload.telnet_enabled = true;
      payload.telnet_port = portNum;
      payload.ssh_username = username.trim();
      payload.ssh_password = password;
    } else if (protocol === 'web') {
      payload.web_enabled = true;
      payload.web_port = portNum;
      payload.web_username = username.trim();
      payload.web_password = password;
    } else {
      payload.snmp_enabled = true;
      payload.snmp_community = password;
      payload.snmp_port = portNum;
    }
    if (snmpSupplement && protocol !== 'snmp') {
      payload.snmp_enabled = true;
      payload.snmp_community = snmpCommunity.trim();
      payload.snmp_port = parseInt(snmpPort, 10) || 161;
    }
    try {
      const created = await createOLT(payload);
      setCreatedId(created.id);
      next(4);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      console.error('Failed to create OLT:', err);
      setError(msg);
    } finally {
      setSaving(false);
    }
  };

  const reset = () => {
    setStep(1);
    setMaxStep(1);
    setName('');
    setIp('');
    setGroup('');
    setProtocol('ssh');
    setPort('22');
    setUsername('');
    setPassword('');
    setSnmpSupplement(false);
    setSnmpCommunity('public');
    setSnmpPort('161');
    setTestResult(null);
    setVendor('HSGQ-E04MID');
    setCreatedId(null);
    setError(null);
  };

  return (
    <div className="space-y-6">
      {/* Header wizard */}
      <div>
        <h3 className="label-caps text-noc-cyan mb-1">{t.wizTitle}</h3>
        <p className="text-sm text-text-muted">{t.wizSubtitle}</p>
      </div>

      {/* Stepper */}
      <div className="flex items-center gap-2">
        {STEP_LABELS.map((label, i) => {
          const n = i + 1;
          const done = n < step;
          const active = n === step;
          const reachable = n <= maxStep;
          return (
            <React.Fragment key={label}>
              <button
                type="button"
                onClick={() => goTo(n)}
                disabled={!reachable}
                className={cn(
                  'flex items-center gap-2 rounded-full px-3 py-1.5 font-mono text-xs transition-colors',
                  active && 'bg-noc-cyan/15 text-noc-cyan border border-noc-cyan/40',
                  done && 'bg-noc-emerald/10 text-noc-emerald border border-noc-emerald/30 cursor-pointer',
                  !active && !done && 'bg-surface-2 text-text-muted border border-border',
                  !reachable && 'opacity-50 cursor-not-allowed',
                )}
              >
                <span className={cn(
                  'flex h-5 w-5 items-center justify-center rounded-full text-[0.6875rem] font-bold',
                  active && 'bg-noc-cyan text-black',
                  done && 'bg-noc-emerald text-black',
                  !active && !done && 'bg-surface-1 text-text-secondary',
                )}>
                  {done ? '✓' : n}
                </span>
                {label}
              </button>
              {n < STEP_LABELS.length && <span className="h-px w-4 bg-border" />}
            </React.Fragment>
          );
        })}
      </div>

      {/* Langkah 1 — info dasar */}
      {step === 1 && (
        <div className="noc-card p-6 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="label-caps block mb-1.5">{t.wizName}</label>
              <input className="noc-input" placeholder="OLT-Bulus" value={name} onChange={(e) => setName(e.target.value)} onBlur={() => setNameTouched(true)} />
              {nameTouched && !name.trim() && <p className="mt-1.5 text-[0.6875rem] text-noc-amber">{t.wizRequired}</p>}
            </div>
            <div>
              <label className="label-caps block mb-1.5">{t.wizIp}</label>
              <input className="noc-input font-mono" placeholder="10.99.0.x" value={ip} onChange={(e) => setIp(e.target.value)} />
              {ip.trim() !== '' && !isValidIp(ip) && (
                <p className="mt-1.5 text-[0.6875rem] text-noc-rose">{t.wizInvalidIp}</p>
              )}
            </div>
            <div>
              <label htmlFor="olt-wiz-group" className="label-caps block mb-1.5">{t.oltGroupFormLabel}</label>
              <input
                id="olt-wiz-group"
                className="noc-input"
                list="olt-wiz-group-options"
                placeholder="Klaten"
                value={group}
                onChange={(e) => setGroup(e.target.value)}
                aria-describedby="olt-wiz-group-hint"
              />
              <datalist id="olt-wiz-group-options">
                {knownGroups.map((g) => (
                  <option key={g} value={g} />
                ))}
              </datalist>
              <p id="olt-wiz-group-hint" className="mt-1.5 text-[0.6875rem] text-text-muted">
                {t.oltGroupFormHint}
              </p>
            </div>
          </div>
          <div className="flex justify-end">
            <button type="button" onClick={() => next(2)} disabled={!isAdmin || !step1Valid} className="btn-primary !h-10 !px-8 disabled:opacity-50">
              {t.wizNext}
            </button>
          </div>
        </div>
      )}

      {/* Langkah 2 — akses & tes */}
      {step === 2 && (
        <div className="noc-card p-6 space-y-4">
          <div>
            <label className="label-caps block mb-1.5">{t.wizProtocol}</label>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
              {(['ssh', 'telnet', 'web', 'snmp'] as const).map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => handleProtocolChange(p)}
                  className={cn(
                    'rounded border px-3 py-2.5 font-mono text-sm uppercase transition-colors',
                    protocol === p
                      ? 'border-noc-cyan/60 bg-noc-cyan/10 text-noc-cyan'
                      : 'border-border bg-surface-2 text-text-secondary hover:text-text-primary',
                  )}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {protocol !== 'snmp' && (
              <div>
                <label className="label-caps block mb-1.5">{t.wizUsername}</label>
                <input className="noc-input" placeholder="admin" value={username} onChange={(e) => setUsername(e.target.value)} />
              </div>
            )}
            <div>
              <label className="label-caps block mb-1.5">{protocol === 'snmp' ? t.wizCommunity : t.wizPassword}</label>
              <input className="noc-input" type="password" placeholder="••••••" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} />
            </div>
            <div>
              <label className="label-caps block mb-1.5">{t.wizPort}</label>
              <input className="noc-input font-mono" type="number" min={1} max={65535} value={port} onChange={(e) => setPort(e.target.value)} />
              {!portValid && <p className="mt-1.5 text-[0.6875rem] text-noc-rose">1–65535</p>}
            </div>
          </div>
          {protocol !== 'snmp' && (
            <div className="space-y-3 rounded border border-border bg-surface-2 p-4">
              <label className="flex items-center gap-2 cursor-pointer">
                <input type="checkbox" checked={snmpSupplement} onChange={(e) => setSnmpSupplement(e.target.checked)} className="accent-noc-cyan" />
                <span className="font-mono text-xs text-text-secondary">{t.wizSnmpSupplement}</span>
              </label>
              {snmpSupplement && (
                <>
                  <p className="text-[0.6875rem] text-text-muted">{t.wizSnmpSupplementHint}</p>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div>
                      <label className="label-caps block mb-1.5">{t.wizCommunity}</label>
                      <input className="noc-input font-mono" type="password" autoComplete="off" value={snmpCommunity} onChange={(e) => setSnmpCommunity(e.target.value)} />
                    </div>
                    <div>
                      <label className="label-caps block mb-1.5">{t.wizPort}</label>
                      <input className="noc-input font-mono" type="number" min={1} max={65535} value={snmpPort} onChange={(e) => setSnmpPort(e.target.value)} />
                    </div>
                  </div>
                </>
              )}
            </div>
          )}
          {error && (
            <div className="rounded bg-noc-rose/10 border border-noc-rose/20 px-4 py-3">
              <span className="font-mono text-xs text-noc-rose">{error}</span>
            </div>
          )}
          <div className="flex justify-between">
            <button type="button" onClick={() => goTo(1)} className="btn-secondary !h-10 !px-6">
              {t.wizBack}
            </button>
            <button type="button" onClick={handleTest} disabled={!isAdmin || !step2Valid || testing} className="btn-primary !h-10 !px-8 disabled:opacity-50">
              {testing ? t.wizTesting : t.wizTestBtn}
            </button>
          </div>
        </div>
      )}

      {/* Langkah 3 — hasil tes */}
      {step === 3 && testResult && (
        <div className="noc-card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <span className={cn('beacon', testResult.reachable ? 'beacon-online' : 'beacon-offline')} />
            <span className={cn('font-mono text-sm font-bold', testResult.reachable ? 'text-noc-emerald' : 'text-noc-rose')}>
              {testResult.reachable ? t.wizReachable : t.wizUnreachable}
            </span>
            <span className="font-mono text-xs text-text-muted uppercase">{testResult.protocol}</span>
          </div>
          {testResult.error && (
            <div className="rounded bg-noc-rose/10 border border-noc-rose/20 px-4 py-3">
              <span className="font-mono text-xs text-noc-rose">{testResult.error}</span>
            </div>
          )}
          {testResult.reachable && (
            <dl className="grid grid-cols-1 md:grid-cols-3 gap-4 font-mono text-sm">
              <div>
                <dt className="label-caps block mb-1">{t.wizVendor}</dt>
                <dd className="text-text-primary">{testResult.vendor_hint ?? '—'}</dd>
              </div>
              <div>
                <dt className="label-caps block mb-1">{t.wizFirmware}</dt>
                <dd className="text-text-primary break-all">{testResult.firmware ?? '—'}</dd>
              </div>
              <div>
                <dt className="label-caps block mb-1">{t.wizModel}</dt>
                <dd className="text-text-primary">{testResult.model ?? '—'}</dd>
              </div>
            </dl>
          )}
          {testResult.reachable && !testResult.collector_supported && (
            <div className="rounded bg-noc-amber/10 border border-noc-amber/30 px-4 py-3">
              <p className="font-mono text-xs font-bold text-noc-amber">{t.wizUnsupported}</p>
              <p className="font-mono text-xs text-text-secondary mt-1">{t.wizUnsupportedNote}</p>
            </div>
          )}
          {testResult.reachable && testResult.collector_supported && (
            <p className="font-mono text-xs text-noc-emerald">{t.wizSupported}</p>
          )}
          <div className="flex justify-between">
            <button type="button" onClick={() => goTo(2)} className="btn-secondary !h-10 !px-6">
              {t.wizBack}
            </button>
            {testResult.reachable ? (
              <button type="button" onClick={() => next(4)} className="btn-primary !h-10 !px-8">
                {t.wizNext}
              </button>
            ) : (
              <button type="button" onClick={handleTest} disabled={testing} className="btn-primary !h-10 !px-8 disabled:opacity-50">
                {testing ? t.wizTesting : t.wizTestBtn}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Langkah 4 — simpan / sukses */}
      {step === 4 && (
        <div className="noc-card p-6 space-y-4">
          {createdId ? (
            <>
              <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
                <span className="beacon beacon-online" />
                <span className="font-mono text-xs text-noc-emerald">{t.wizSuccess}</span>
              </div>
              <div className="flex gap-3">
                <a href={`/olt/${createdId}`} className="btn-primary !h-10 !px-8 inline-flex items-center">
                  {t.wizViewOlt}
                </a>
                <button type="button" onClick={reset} className="btn-secondary !h-10 !px-6">
                  {t.wizTitle}
                </button>
              </div>
            </>
          ) : (
            <>
              <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 font-mono text-sm">
                <div>
                  <dt className="label-caps block mb-1">{t.wizName}</dt>
                  <dd className="text-text-primary">{name}</dd>
                </div>
                <div>
                  <dt className="label-caps block mb-1">{t.wizIp}</dt>
                  <dd className="text-text-primary">{ip}</dd>
                </div>
                <div>
                  <dt className="label-caps block mb-1">{t.oltGroupFormLabel}</dt>
                  <dd className="text-text-primary">{group || '—'}</dd>
                </div>
                <div>
                  <dt className="label-caps block mb-1">{t.wizProtocol}</dt>
                  <dd className="text-text-primary uppercase">{protocol} : {port}</dd>
                </div>
                {testResult && (
                  <>
                    <div>
                      <dt className="label-caps block mb-1">{t.wizVendor}</dt>
                      <dd className="text-text-primary">{testResult.vendor_hint ?? '—'}</dd>
                    </div>
                    <div>
                      <dt className="label-caps block mb-1">{t.wizFirmware}</dt>
                      <dd className="text-text-primary break-all">{testResult.firmware ?? '—'}</dd>
                    </div>
                  </>
                )}
              </dl>
              <div>
                <label className="label-caps block mb-1.5">{t.wizVendorManual}</label>
                <select className="noc-select" value={vendor} onChange={(e) => setVendor(e.target.value)}>
                  {vendorOptions.map((v) => (
                    <option key={v} value={v}>{v}</option>
                  ))}
                </select>
              </div>
              {!testResult && (
                <p className="font-mono text-xs text-noc-amber">{t.wizTestFirst}</p>
              )}
              {error && (
                <div className="rounded bg-noc-rose/10 border border-noc-rose/20 px-4 py-3">
                  <span className="font-mono text-xs text-noc-rose">{error}</span>
                </div>
              )}
              <div className="flex justify-between">
                <button type="button" onClick={() => goTo(3)} disabled={!testResult} className="btn-secondary !h-10 !px-6 disabled:opacity-50">
                  {t.wizBack}
                </button>
                <button type="button" onClick={handleSave} disabled={!isAdmin || saving || !testResult} className="btn-primary !h-10 !px-8 disabled:opacity-50">
                  {saving ? t.wizSaving : t.wizSave}
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {!isAdmin && <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>}
    </div>
  );
}

// --- Threshold Form ---
function ThresholdForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const [threshold, setThreshold] = useState<Threshold | null>(null);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState(false);

  useEffect(() => {
    fetchThresholds().then(setThreshold);
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!threshold) return;
    setSaving(true);
    setSuccess(false);
    await updateThresholds(threshold);
    setSuccess(true);
    setSaving(false);
  };

  if (!threshold) return <div className="flex items-center justify-center py-12"><div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" /></div>;

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="noc-card p-6 space-y-4">
        <h3 className="label-caps text-noc-cyan mb-2">Ambang Batas Daya Optik Rx (dBm)</h3>
        <p className="text-xs text-text-muted mb-4">Tentukan batas daya Rx untuk setiap jenjang klasifikasi. Nilai semakin negatif = sinyal semakin buruk.</p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="label-caps block mb-1.5">
              <span className="inline-block w-2.5 h-2.5 rounded-full mr-2" style={{ background: '#4EDEA3' }} />
              Normal Min (dBm)
            </label>
            <input className="noc-input font-mono" type="number" step="0.1" value={threshold.normal_min} onChange={(e) => setThreshold({ ...threshold, normal_min: parseFloat(e.target.value) })} disabled={!isAdmin} />
          </div>
          <div>
            <label className="label-caps block mb-1.5">
              <span className="inline-block w-2.5 h-2.5 rounded-full mr-2" style={{ background: '#F59E0B' }} />
              Warning / Peringatan Min (dBm)
            </label>
            <input className="noc-input font-mono" type="number" step="0.1" value={threshold.warning_min} onChange={(e) => setThreshold({ ...threshold, warning_min: parseFloat(e.target.value) })} disabled={!isAdmin} />
          </div>
          <div>
            <label className="label-caps block mb-1.5">
              <span className="inline-block w-2.5 h-2.5 rounded-full mr-2" style={{ background: '#F43F5E' }} />
              Kritis Min (dBm)
            </label>
            <input className="noc-input font-mono" type="number" step="0.1" value={threshold.critical_min} onChange={(e) => setThreshold({ ...threshold, critical_min: parseFloat(e.target.value) })} disabled={!isAdmin} />
          </div>
          <div>
            <label className="label-caps block mb-1.5">
              <span className="inline-block w-2.5 h-2.5 rounded-full mr-2" style={{ background: '#dc2626' }} />
              Sangat Kritis Min (dBm)
            </label>
            <input className="noc-input font-mono" type="number" step="0.1" value={threshold.very_critical_min} onChange={(e) => setThreshold({ ...threshold, very_critical_min: parseFloat(e.target.value) })} disabled={!isAdmin} />
          </div>
        </div>
      </div>

      {success && (
        <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
          <span className="beacon beacon-online" />
          <span className="font-mono text-xs text-noc-emerald">{t.savedSuccess}</span>
        </div>
      )}

      <button type="submit" disabled={!isAdmin || saving} className="btn-primary !h-10 !px-8 disabled:opacity-50">
        {saving ? t.saving : t.saveSettings}
      </button>
      {!isAdmin && <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>}
    </form>
  );
}

// --- Polling Form ---
function PollingForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const [polling, setPolling] = useState<PollingInterval | null>(null);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState(false);

  useEffect(() => {
    fetchPollingInterval().then(setPolling);
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!polling) return;
    setSaving(true);
    setSuccess(false);
    await updatePollingInterval(polling);
    setSuccess(true);
    setSaving(false);
  };

  if (!polling) return <div className="flex items-center justify-center py-12"><div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" /></div>;

  const fields = [
    { key: 'olt_status', label: 'Status OLT' },
    { key: 'pon_status', label: 'Status PON' },
    { key: 'onu_status', label: 'Status ONU' },
    { key: 'optical_power', label: 'Daya Optik Rx/Tx' },
    { key: 'cpu_memory', label: 'CPU & Memori' },
  ] as const;

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="noc-card p-6 space-y-4">
        <h3 className="label-caps text-noc-cyan mb-2">Interval Polling (Detik)</h3>
        <p className="text-xs text-text-muted mb-4">Minimal 10 detik. Nilai lebih rendah meningkatkan frekuensi pemantauan serta beban CPU OLT.</p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {fields.map(({ key, label }) => (
            <div key={key}>
              <label className="label-caps block mb-1.5">{label}</label>
              <div className="flex items-center gap-2">
                <input
                  className="noc-input font-mono"
                  type="number"
                  min="10"
                  value={polling[key]}
                  onChange={(e) => setPolling({ ...polling, [key]: parseInt(e.target.value) || 10 })}
                  disabled={!isAdmin}
                />
                <span className="font-mono text-xs text-text-muted whitespace-nowrap">detik</span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {success && (
        <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
          <span className="beacon beacon-online" />
          <span className="font-mono text-xs text-noc-emerald">{t.savedSuccess}</span>
        </div>
      )}

      <button type="submit" disabled={!isAdmin || saving} className="btn-primary !h-10 !px-8 disabled:opacity-50">
        {saving ? t.saving : t.saveSettings}
      </button>
      {!isAdmin && <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>}
    </form>
  );
}

// --- Penamaan Otomatis ONU ---
function AutoNamingForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const [cfg, setCfg] = useState<AutoNamingConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchAutoNamingConfig().then(setCfg).catch(() => setCfg(null));
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cfg) return;
    setSaving(true);
    setSuccess(false);
    setError(null);
    try {
      const updated = await updateAutoNamingConfig({
        enabled: cfg.enabled,
        interval_minutes: cfg.interval_minutes,
        max_per_olt: cfg.max_per_olt,
      });
      setCfg(updated);
      setSuccess(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal menyimpan.');
    }
    setSaving(false);
  };

  if (!cfg) return <div className="flex items-center justify-center py-12"><div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" /></div>;

  const summary = (cfg.last_run_summary ?? {}) as Record<string, unknown>;
  const totals = (summary.totals ?? {}) as Record<string, number>;
  const lastRunAt = cfg.last_run_at ? new Date(cfg.last_run_at) : null;

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="noc-card p-6 space-y-4">
        <h3 className="label-caps text-noc-cyan mb-2">{t.autoNamingTitle}</h3>
        <p className="text-xs text-text-muted mb-4">{t.autoNamingSubtitle}</p>

        <label className="flex items-start gap-3 cursor-pointer">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-[#57ACBF]"
            checked={cfg.enabled}
            onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })}
            disabled={!isAdmin}
          />
          <span>
            <span className="block text-sm font-medium text-text-primary">{t.autoNamingEnabled}</span>
            <span className="block text-xs text-text-muted mt-0.5">{t.autoNamingEnabledHint}</span>
          </span>
        </label>

        {cfg.enabled && (
          <div className="rounded border border-noc-amber/30 bg-noc-amber/10 px-4 py-3">
            <p className="font-mono text-xs text-noc-amber">{t.autoNamingWarning}</p>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="label-caps block mb-1.5">{t.autoNamingInterval}</label>
            <div className="flex items-center gap-2">
              <input
                className="noc-input font-mono"
                type="number"
                min="15"
                max="1440"
                value={cfg.interval_minutes}
                onChange={(e) => setCfg({ ...cfg, interval_minutes: parseInt(e.target.value) || 60 })}
                disabled={!isAdmin}
              />
              <span className="font-mono text-xs text-text-muted whitespace-nowrap">menit</span>
            </div>
          </div>
          <div>
            <label className="label-caps block mb-1.5">{t.autoNamingMaxPerOlt}</label>
            <div className="flex items-center gap-2">
              <input
                className="noc-input font-mono"
                type="number"
                min="1"
                max="20"
                value={cfg.max_per_olt}
                onChange={(e) => setCfg({ ...cfg, max_per_olt: parseInt(e.target.value) || 5 })}
                disabled={!isAdmin}
              />
              <span className="font-mono text-xs text-text-muted whitespace-nowrap">ONU</span>
            </div>
          </div>
        </div>
      </div>

      <div className="noc-card p-6 space-y-3">
        <h3 className="label-caps text-noc-cyan">{t.autoNamingLastRun}</h3>
        {!lastRunAt ? (
          <p className="font-mono text-xs text-text-muted">{t.autoNamingNeverRun}</p>
        ) : (
          <div className="font-mono text-xs text-text-secondary space-y-1">
            {/* Polish #12: toLocaleString() tanpa locale = format US M/D/Y. */}
            <p>{formatDateTimeId(lastRunAt)}</p>
            <p>
              eligible {totals.eligible ?? 0}
              {' · '}renamed {totals.renamed ?? totals.would_rename ?? 0}
              {' · '}gagal {totals.failed ?? totals.error ?? 0}
              {' · '}Sraten dikecualikan {totals['excluded-sraten'] ?? 0}
              {' · '}tanpa WAN MAC {totals['skipped-no-wan-mac'] ?? 0}
            </p>
            {typeof summary.error === 'string' && summary.error && (
              <p className="text-noc-rose">{summary.error}</p>
            )}
          </div>
        )}
      </div>

      <div className="noc-card p-6 space-y-3">
        <h3 className="label-caps text-noc-cyan">{t.autoNamingSnapshots}</h3>
        {(cfg.snapshots ?? []).length === 0 ? (
          <p className="font-mono text-xs text-text-muted">—</p>
        ) : (
          <div className="space-y-1.5">
            {(cfg.snapshots ?? []).map((s) => (
              <div key={s.region} className="flex items-center justify-between font-mono text-xs">
                <span className="text-text-primary">{s.region}</span>
                <span className={s.fresh ? 'text-noc-emerald' : 'text-noc-rose'}>
                  {s.fresh
                    ? `${t.autoNamingSnapshotFresh} · ${s.age_seconds ?? '?'} dtk · ${s.secrets} secrets / ${s.active} aktif`
                    : `${t.autoNamingSnapshotStale}${s.error ? ` · ${s.error}` : ''}`}
                </span>
              </div>
            ))}
          </div>
        )}
        {(cfg.save_broken_ips ?? []).length > 0 && (
          <div className="rounded border border-noc-rose/30 bg-noc-rose/10 px-4 py-3 mt-3">
            <p className="font-mono text-xs text-noc-rose">{t.autoNamingSaveBroken}</p>
            <p className="font-mono text-xs text-text-secondary mt-1">{(cfg.save_broken_ips ?? []).join(', ')}</p>
          </div>
        )}
      </div>

      {error && (
        <div className="rounded border border-noc-rose/30 bg-noc-rose/10 px-4 py-3">
          <p className="font-mono text-xs text-noc-rose">{error}</p>
        </div>
      )}

      {success && (
        <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
          <span className="beacon beacon-online" />
          <span className="font-mono text-xs text-noc-emerald">{t.savedSuccess}</span>
        </div>
      )}

      <button type="submit" disabled={!isAdmin || saving} className="btn-primary !h-10 !px-8 disabled:opacity-50">
        {saving ? t.saving : t.saveSettings}
      </button>
      {!isAdmin && <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>}
    </form>
  );
}

// --- Otomatisasi Terjadwal (toggle auto-apply rekonsiliasi nama + pruning) ---
function AutoApplyForm({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const [cfg, setCfg] = useState<AutoApplyConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchAutoApplyConfig().then(setCfg).catch(() => setCfg(null));
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cfg) return;
    setSaving(true);
    setSuccess(false);
    setError(null);
    try {
      const updated = await updateAutoApplyConfig({
        name_recon_auto_apply: cfg.name_recon_auto_apply,
        pruning_auto_apply: cfg.pruning_auto_apply,
      });
      setCfg(updated);
      setSuccess(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Gagal menyimpan.');
    }
    setSaving(false);
  };

  if (!cfg) return <div className="flex items-center justify-center py-12"><div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" /></div>;

  const renderLastRun = (
    run: AutoApplyConfig['last_name_recon_run'],
    updatedLabel: string,
  ) => {
    if (!run || !run.started_at) {
      return <p className="font-mono text-xs text-text-muted">{t.autoApplyNeverRun}</p>;
    }
    const at = new Date(run.started_at);
    const count = run.total_updated ?? run.total_deleted ?? 0;
    return (
      <div className="font-mono text-xs text-text-secondary space-y-1">
        {/* Polish #12: toLocaleString() tanpa locale = format US M/D/Y. */}
        <p>{formatDateTimeId(at)}</p>
        <p>
          {run.dry_run ? t.autoApplyDryRun : t.autoApplyApplied}
          {' · '}{run.total_candidates ?? 0} {t.autoApplyCandidates}
          {' · '}{count} {updatedLabel}
          {' · '}{run.status ?? '—'}
        </p>
        {typeof run.error === 'string' && run.error && (
          <p className="text-noc-rose">{run.error}</p>
        )}
      </div>
    );
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="noc-card p-6 space-y-4">
        <h3 className="label-caps text-noc-cyan mb-2">{t.autoApplyTitle}</h3>
        <p className="text-xs text-text-muted mb-4">{t.autoApplySubtitle}</p>

        <label className="flex items-start gap-3 cursor-pointer">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-[#57ACBF]"
            checked={cfg.name_recon_auto_apply}
            onChange={(e) => setCfg({ ...cfg, name_recon_auto_apply: e.target.checked })}
            disabled={!isAdmin}
          />
          <span>
            <span className="block text-sm font-medium text-text-primary">{t.autoApplyNameRecon}</span>
            <span className="block text-xs text-text-muted mt-0.5">{t.autoApplyNameReconHint}</span>
          </span>
        </label>

        <label className="flex items-start gap-3 cursor-pointer">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-[#57ACBF]"
            checked={cfg.pruning_auto_apply}
            onChange={(e) => setCfg({ ...cfg, pruning_auto_apply: e.target.checked })}
            disabled={!isAdmin}
          />
          <span>
            <span className="block text-sm font-medium text-text-primary">{t.autoApplyPruning}</span>
            <span className="block text-xs text-text-muted mt-0.5">{t.autoApplyPruningHint}</span>
          </span>
        </label>
      </div>

      <div className="noc-card p-6 space-y-3">
        <h3 className="label-caps text-noc-cyan">{t.autoApplyLastRun} — {t.autoApplyNameRecon}</h3>
        {renderLastRun(cfg.last_name_recon_run, t.autoApplyUpdated)}
      </div>

      <div className="noc-card p-6 space-y-3">
        <h3 className="label-caps text-noc-cyan">{t.autoApplyLastRun} — {t.autoApplyPruning}</h3>
        {renderLastRun(cfg.last_pruning_run, t.autoApplyDeleted)}
      </div>

      {error && (
        <div className="rounded border border-noc-rose/30 bg-noc-rose/10 px-4 py-3">
          <p className="font-mono text-xs text-noc-rose">{error}</p>
        </div>
      )}

      {success && (
        <div className="flex items-center gap-2 rounded bg-noc-emerald/10 border border-noc-emerald/20 px-4 py-3">
          <span className="beacon beacon-online" />
          <span className="font-mono text-xs text-noc-emerald">{t.savedSuccess}</span>
        </div>
      )}

      <button type="submit" disabled={!isAdmin || saving} className="btn-primary !h-10 !px-8 disabled:opacity-50">
        {saving ? t.saving : t.saveSettings}
      </button>
      {!isAdmin && <p className="font-mono text-xs text-noc-amber mt-2">{t.adminNotice}</p>}
    </form>
  );
}
