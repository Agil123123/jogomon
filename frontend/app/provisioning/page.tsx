'use client';

// Provisioning ONU — Authorization Presets (Fase 2B #6, HSGQ EPON).
// MVP = manual apply dengan preview + persetujuan eksplisit.
// TIDAK ada auto-apply / cron. Sraten dikecualikan (backend menolak).
// Speed/VLAN hanya port 1 (GE utama). Perintah CLI ditampilkan apa adanya
// di preview supaya NOC tahu persis yang akan dijalankan.

import { useState, useEffect, useCallback } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import {
  fetchProvisioningPresets, createProvisioningPreset, updateProvisioningPreset,
  deleteProvisioningPreset, fetchProvisioningMatch, previewProvisioningApply,
  applyProvisioningPreset, rebootProvisioningOnu, fetchProvisioningAudit,
  fetchOLTList,
  type ProvisioningPreset, type ProvisioningPresetInput, type MatchedOnu,
  type PreviewResult, type ApplyResult, type ProvisioningAuditRow,
} from '@/lib/api';
import { useTranslation } from '@/lib/i18n';
import { formatDateTimeId } from '@/lib/utils';
import { useRouter } from 'next/navigation';

const resultClass: Record<string, string> = {
  applied: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20',
  failed: 'text-rose-300 bg-rose-400/10 border-rose-400/20',
  'failed-verify': 'text-rose-300 bg-rose-400/10 border-rose-400/20',
  skipped: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
  dry_run: 'text-sky-300 bg-sky-400/10 border-sky-400/20',
};

const inputCls = 'noc-input';
const selectCls = 'rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm';
const btnCls = 'rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary disabled:opacity-50';
const btnPrimaryCls = 'rounded-md border border-noc-cyan/40 bg-noc-cyan/10 px-4 py-2 font-mono text-xs uppercase tracking-wider text-noc-cyan hover:bg-noc-cyan/20 disabled:opacity-50';
const btnDangerCls = 'rounded-md border border-rose-400/40 bg-rose-400/10 px-4 py-2 font-mono text-xs uppercase tracking-wider text-rose-300 hover:bg-rose-400/20 disabled:opacity-50';

function fmtKbps(v: number | null | undefined): string {
  if (v == null) return '—';
  return v >= 1000 ? `${(v / 1000).toLocaleString('id-ID')} Mbps` : `${v} kbps`;
}

function templateSummary(p: ProvisioningPreset): string {
  const t = p.template || {};
  const parts: string[] = [];
  if (t.naming_pattern) parts.push(`nama: ${t.naming_pattern}`);
  if (t.speed_down_kbps != null) parts.push(`↓ ${fmtKbps(t.speed_down_kbps)}`);
  if (t.speed_up_kbps != null) parts.push(`↑ ${fmtKbps(t.speed_up_kbps)}`);
  if (t.vlan != null) parts.push(`VLAN ${t.vlan}`);
  if (t.zone) parts.push(`zona: ${t.zone}`);
  return parts.length ? parts.join(' · ') : '— (template kosong)';
}

function conditionsSummary(p: ProvisioningPreset): string {
  const c = p.conditions || {};
  const parts: string[] = [];
  if (c.pon?.length) parts.push(`PON ${c.pon.join(', ')}`);
  if (c.sn_pattern) parts.push(`SN ~ ${c.sn_pattern}`);
  if (c.name_pattern) parts.push(`nama ~ ${c.name_pattern}`);
  if (c.onu_type) parts.push(`tipe ${c.onu_type}`);
  return parts.length ? parts.join(' · ') : 'Semua ONU (hati-hati!)';
}

type WizardState = {
  name: string;
  description: string;
  oltId: string; // '' = semua OLT
  ponText: string; // "1,2" atau kosong
  snPattern: string;
  namePattern: string;
  namingPattern: string;
  speedDown: string;
  speedUp: string;
  vlan: string;
  zone: string;
  isDefault: boolean;
};

const emptyWizard: WizardState = {
  name: '', description: '', oltId: '', ponText: '', snPattern: '',
  namePattern: '', namingPattern: '', speedDown: '', speedUp: '',
  vlan: '', zone: '', isDefault: false,
};

/** Polish #17(b): Before/After sebagai tabel key-value, bukan JSON satu baris.
 *  Objek bersarang (mis. rate: {down, up}) diratakan satu level. Baris yang
 *  berubah ditandai; nilai kosong tampil "—". */
function flattenConfig(obj: Record<string, unknown>, prefix = ''): [string, string][] {
  const rows: [string, string][] = [];
  for (const [k, v] of Object.entries(obj ?? {})) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      rows.push(...flattenConfig(v as Record<string, unknown>, key));
    } else if (Array.isArray(v)) {
      rows.push([key, v.join(', ')]);
    } else {
      rows.push([key, v === null || v === undefined || v === '' ? '—' : String(v)]);
    }
  }
  return rows;
}

function ConfigDiffTable({ before, after }: { before: Record<string, unknown>; after: Record<string, unknown> }) {
  // Bonus (i): baris yang tidak berubah disembunyikan secara default supaya
  // perubahan asli (speed/VLAN/nama) langsung terlihat — model, vendor,
  // rate.2–4, vlan.2–4 yang "— → —" tidak lagi menenggelamkan diff.
  // Toggle menampilkan kembali baris yang tidak berubah. Bila TIDAK ADA
  // baris yang berubah, tampilkan semuanya (supaya NOC melihat bahwa
  // memang tidak ada yang berubah, bukan tabel kosong).
  const [showUnchanged, setShowUnchanged] = useState(false);
  const b = new Map(flattenConfig(before));
  const a = new Map(flattenConfig(after));
  const keys = Array.from(new Set([...b.keys(), ...a.keys()])).sort();
  if (!keys.length) return <span className="font-mono text-xs text-text-muted">(tidak ada perubahan — template kosong untuk ONU ini)</span>;
  const changedKeys = keys.filter((k) => (b.get(k) ?? '—') !== (a.get(k) ?? '—'));
  const unchangedKeys = keys.filter((k) => (b.get(k) ?? '—') === (a.get(k) ?? '—'));
  const shownKeys = showUnchanged || !changedKeys.length ? keys : changedKeys;
  return (
    <div>
    <table className="w-full text-left font-mono text-xs">
      <thead>
        <tr className="text-text-muted">
          <th className="py-1 pr-2 font-normal">Field</th>
          <th className="py-1 pr-2 font-normal">Sebelum</th>
          <th className="py-1 font-normal">Sesudah</th>
        </tr>
      </thead>
      <tbody>
        {shownKeys.map((k) => {
          const bv = b.get(k) ?? '—';
          const av = a.get(k) ?? '—';
          const changed = bv !== av;
          return (
            <tr key={k} className={changed ? 'text-text-primary' : 'text-text-muted'}>
              <td className="py-1 pr-2">{k}</td>
              <td className="py-1 pr-2">{bv}</td>
              <td className="py-1">{changed ? <strong className="text-noc-cyan">{av}</strong> : av}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
    {unchangedKeys.length > 0 && changedKeys.length > 0 && (
      <button type="button" onClick={() => setShowUnchanged((v) => !v)} className="mt-1 font-mono text-xs text-text-muted underline decoration-dotted underline-offset-2 hover:text-noc-cyan">
        {showUnchanged ? 'Sembunyikan yang tidak berubah' : `Tampilkan yang tidak berubah (${unchangedKeys.length})`}
      </button>
    )}
    </div>
  );
}

export default function ProvisioningPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const router = useRouter();
  const { t } = useTranslation();
  const [tab, setTab] = useState<'preset' | 'match' | 'audit'>('preset');
  const [presets, setPresets] = useState<ProvisioningPreset[]>([]);
  const [presetsLoading, setPresetsLoading] = useState(true);
  const [presetsError, setPresetsError] = useState<string | null>(null);
  const [olts, setOlts] = useState<{ id: string; name: string; vendor: string; ip_address: string; status: string }[]>([]);

  // Wizard buat/edit preset
  const [wizardOpen, setWizardOpen] = useState(false);
  const [wizardStep, setWizardStep] = useState(0);
  // Polish #16: pola yang sama seperti wizard Tambah OLT di Settings
  // (maxStep + goTo + step1Valid) — step pill 2/3/4 tidak bisa diklik
  // sebelum langkah 1 valid (Nama terisi).
  const [wizardMaxStep, setWizardMaxStep] = useState(0);
  const [wizardNameTouched, setWizardNameTouched] = useState(false);
  const [wizard, setWizard] = useState<WizardState>(emptyWizard);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [wizardBusy, setWizardBusy] = useState(false);
  const [wizardError, setWizardError] = useState<string | null>(null);

  // Match + preview + apply
  const [matchPresetId, setMatchPresetId] = useState('');
  const [matchOltId, setMatchOltId] = useState('');
  const [matched, setMatched] = useState<MatchedOnu[]>([]);
  const [matchLoading, setMatchLoading] = useState(false);
  const [matchError, setMatchError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [applyConfirm, setApplyConfirm] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [applyResult, setApplyResult] = useState<ApplyResult | null>(null);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [rebootBusy, setRebootBusy] = useState<string | null>(null);
  const [rebootMsg, setRebootMsg] = useState<string | null>(null);

  // Riwayat
  const [auditRows, setAuditRows] = useState<ProvisioningAuditRow[]>([]);
  const [auditLoading, setAuditLoading] = useState(true);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditResult, setAuditResult] = useState('all');

  useEffect(() => { hydrate(); }, [hydrate]);

  const loadPresets = useCallback(async () => {
    try {
      setPresetsError(null);
      setPresets(await fetchProvisioningPresets());
    } catch (e) { setPresetsError(e instanceof Error ? e.message : 'Gagal memuat preset'); }
    finally { setPresetsLoading(false); }
  }, []);
  const loadOlts = useCallback(async () => {
    try { setOlts(await fetchOLTList()); } catch { /* abaikan — dropdown OLT opsional */ }
  }, []);
  const loadAudit = useCallback(async () => {
    try {
      setAuditError(null);
      setAuditRows(await fetchProvisioningAudit({
        result: auditResult === 'all' ? undefined : auditResult,
        limit: 200,
      }));
    } catch (e) { setAuditError(e instanceof Error ? e.message : 'Gagal memuat riwayat'); }
    finally { setAuditLoading(false); }
  }, [auditResult]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    loadPresets();
    loadOlts();
    loadAudit();
  }, [hasHydrated, isAuthenticated, router, loadPresets, loadOlts, loadAudit]);

  if (!hasHydrated || !isAuthenticated) return <MainLayout><div className="min-h-[60vh]" /></MainLayout>;

  const selectedPreset = presets.find((p) => p.id === matchPresetId) || null;
  const selectedIds = Array.from(selected);

  // --- Wizard ---
  const wizardStep1Valid = wizard.name.trim().length > 0;
  const goToWizardStep = (i: number) => {
    if (i <= wizardMaxStep) { setWizardStep(i); setWizardError(null); }
  };
  const nextWizardStep = () => {
    const n = Math.min(wizardStep + 1, 3);
    setWizardMaxStep(Math.max(wizardMaxStep, n));
    setWizardStep(n);
    setWizardError(null);
  };
  const openCreateWizard = () => {
    setEditingId(null);
    setWizard(emptyWizard);
    setWizardStep(0);
    setWizardMaxStep(0);
    setWizardNameTouched(false);
    setWizardError(null);
    setWizardOpen(true);
  };
  const openEditWizard = (p: ProvisioningPreset) => {
    setEditingId(p.id);
    setWizard({
      name: p.name,
      description: p.description || '',
      oltId: p.olt_id || '',
      ponText: (p.conditions?.pon || []).join(','),
      snPattern: p.conditions?.sn_pattern || '',
      namePattern: p.conditions?.name_pattern || '',
      namingPattern: p.template?.naming_pattern || '',
      speedDown: p.template?.speed_down_kbps != null ? String(p.template.speed_down_kbps) : '',
      speedUp: p.template?.speed_up_kbps != null ? String(p.template.speed_up_kbps) : '',
      vlan: p.template?.vlan != null ? String(p.template.vlan) : '',
      zone: p.template?.zone || '',
      isDefault: p.is_default,
    });
    setWizardStep(0);
    // Edit preset yang sudah ada: Nama sudah terisi -> semua langkah terbuka.
    setWizardMaxStep(3);
    setWizardNameTouched(false);
    setWizardError(null);
    setWizardOpen(true);
  };
  const wizardToInput = (): ProvisioningPresetInput => {
    const pon = wizard.ponText.split(',').map((s) => s.trim()).filter(Boolean).map(Number).filter((n) => Number.isInteger(n) && n >= 1 && n <= 4);
    return {
      name: wizard.name.trim(),
      description: wizard.description.trim() || undefined,
      olt_id: wizard.oltId || null,
      conditions: {
        pon: pon.length ? pon : null,
        sn_pattern: wizard.snPattern.trim() || null,
        name_pattern: wizard.namePattern.trim() || null,
      },
      template: {
        naming_pattern: wizard.namingPattern.trim() || null,
        speed_down_kbps: wizard.speedDown.trim() ? Number(wizard.speedDown) : null,
        speed_up_kbps: wizard.speedUp.trim() ? Number(wizard.speedUp) : null,
        vlan: wizard.vlan.trim() ? Number(wizard.vlan) : null,
        zone: wizard.zone.trim() || null,
      },
      is_default: wizard.isDefault,
    };
  };
  const saveWizard = async () => {
    setWizardBusy(true);
    setWizardError(null);
    try {
      const input = wizardToInput();
      if (!input.name) throw new Error('Nama preset wajib diisi.');
      if (input.template && input.template.speed_down_kbps != null && (input.template.speed_down_kbps < 128 || input.template.speed_down_kbps > 1024000)) throw new Error('Speed download harus 128–1024000 kbps.');
      if (input.template && input.template.speed_up_kbps != null && (input.template.speed_up_kbps < 128 || input.template.speed_up_kbps > 1024000)) throw new Error('Speed upload harus 128–1024000 kbps.');
      if (input.template && input.template.vlan != null && (input.template.vlan < 1 || input.template.vlan > 4094)) throw new Error('VLAN harus 1–4094.');
      if (editingId) await updateProvisioningPreset(editingId, input);
      else await createProvisioningPreset(input);
      setWizardOpen(false);
      await loadPresets();
    } catch (e) { setWizardError(e instanceof Error ? e.message : 'Gagal menyimpan preset'); }
    finally { setWizardBusy(false); }
  };
  const deletePreset = async (p: ProvisioningPreset) => {
    if (!window.confirm(`Hapus preset "${p.name}"? Riwayat audit tetap tersimpan.`)) return;
    try {
      await deleteProvisioningPreset(p.id);
      await loadPresets();
      if (matchPresetId === p.id) { setMatchPresetId(''); setMatched([]); setSelected(new Set()); setPreview(null); }
    } catch (e) { setPresetsError(e instanceof Error ? e.message : 'Gagal menghapus preset'); }
  };

  // --- Match / preview / apply ---
  const loadMatch = async () => {
    if (!matchPresetId) return;
    setMatchLoading(true);
    setMatchError(null);
    setPreview(null);
    setApplyResult(null);
    setSelected(new Set());
    try {
      const preset = presets.find((p) => p.id === matchPresetId);
      const oltId = preset?.olt_id || matchOltId || undefined;
      if (!oltId && !preset?.olt_id) throw new Error('Preset ini global — pilih OLT dulu.');
      setMatched(await fetchProvisioningMatch(matchPresetId, oltId));
    } catch (e) { setMatchError(e instanceof Error ? e.message : 'Gagal memuat ONU cocok'); }
    finally { setMatchLoading(false); }
  };
  const toggleSelect = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else {
        if (next.size >= 5) { window.alert('Maksimal 5 ONU per batch.'); return next; }
        next.add(id);
      }
      return next;
    });
  };
  const runPreview = async () => {
    if (!matchPresetId || selectedIds.length === 0) return;
    setPreviewLoading(true);
    setPreviewError(null);
    setApplyConfirm(false);
    setApplyResult(null);
    try {
      setPreview(await previewProvisioningApply(matchPresetId, selectedIds));
    } catch (e) { setPreviewError(e instanceof Error ? e.message : 'Gagal preview'); }
    finally { setPreviewLoading(false); }
  };
  const runApply = async () => {
    if (!matchPresetId || selectedIds.length === 0) return;
    setApplyBusy(true);
    setApplyError(null);
    try {
      const res = await applyProvisioningPreset(matchPresetId, selectedIds);
      setApplyResult(res);
      setApplyConfirm(false);
      setPreview(null);
      setSelected(new Set());
      await loadAudit();
    } catch (e) { setApplyError(e instanceof Error ? e.message : 'Gagal menerapkan preset'); }
    finally { setApplyBusy(false); }
  };
  const runReboot = async (onu: MatchedOnu) => {
    if (!window.confirm(`Reboot ONU ${onu.pon_label}:${onu.onu_index} (${onu.name || 'tanpa nama'})? ONU akan mati sebentar lalu online lagi.`)) return;
    setRebootBusy(onu.onu_id);
    setRebootMsg(null);
    try {
      const r = await rebootProvisioningOnu(onu.onu_id);
      setRebootMsg(r.result === 'applied'
        ? (r.note || `Perintah reboot terkirim ke ${onu.pon_label}:${onu.onu_index} — verifikasi ONU kembali online di polling berikutnya.`)
        : `Reboot ${r.result}: ${r.error || ''}`);
      await loadAudit();
    } catch (e) { setRebootMsg(e instanceof Error ? e.message : 'Gagal reboot'); }
    finally { setRebootBusy(null); }
  };

  const wizardSteps = ['Dasar', 'Kondisi', 'Template', 'Tinjau'];
  const hsgqOlts = olts.filter((o) => o.vendor.startsWith('HSGQ'));

  return (
    <MainLayout>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="page-title">Provisioning ONU</h1>
            <p className="page-subtitle">Preset = aturan + template konfigurasi (speed / VLAN / nama). Diterapkan manual dengan preview — tidak ada auto-apply. HSGQ EPON saja; Sraten dikecualikan.</p>
          </div>
          <button onClick={openCreateWizard} className={btnPrimaryCls}>+ Buat Preset</button>
        </div>

        <div className="flex gap-2" role="tablist" aria-label="Provisioning">
          <button role="tab" aria-selected={tab === 'preset'} onClick={() => setTab('preset')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'preset' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>Preset</button>
          <button role="tab" aria-selected={tab === 'match'} onClick={() => setTab('match')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'match' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>ONU Cocok</button>
          <button role="tab" aria-selected={tab === 'audit'} onClick={() => setTab('audit')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'audit' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>Riwayat</button>
        </div>

        {presetsError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{presetsError}</div>}

        {/* ============ TAB PRESET ============ */}
        {tab === 'preset' && (
          <div className="space-y-4">
            {wizardOpen && (
              <div className="rounded-md border border-white/10 bg-surface-1 p-4 space-y-4">
                <div className="flex items-center justify-between">
                  <h2 className="text-base font-semibold">{editingId ? 'Ubah Preset' : 'Preset Baru'} — Langkah {wizardStep + 1}/4: {wizardSteps[wizardStep]}</h2>
                  <button onClick={() => setWizardOpen(false)} className={btnCls}>Batal</button>
                </div>
                <div className="flex gap-2">
                  {wizardSteps.map((s, i) => {
                    const reachable = i <= wizardMaxStep;
                    return (
                      <button key={s} onClick={() => goToWizardStep(i)} disabled={!reachable} className={`rounded-md border px-3 py-1 font-mono text-xs uppercase ${i === wizardStep ? 'border-noc-cyan/40 bg-noc-cyan/10 text-noc-cyan' : 'border-white/10 text-text-muted'} ${!reachable ? 'cursor-not-allowed opacity-50' : ''}`}>{i + 1}. {s}</button>
                    );
                  })}
                </div>
                {wizardStep === 0 && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="space-y-1 text-sm">Nama preset *
                      <input value={wizard.name} onChange={(e) => setWizard({ ...wizard, name: e.target.value })} onBlur={() => setWizardNameTouched(true)} placeholder="Mis. PAKET-10M" className={inputCls} />
                      {wizardNameTouched && !wizardStep1Valid && <span className="block text-xs text-noc-amber">Wajib diisi</span>}
                    </label>
                    <label className="space-y-1 text-sm">OLT (kosong = semua OLT)
                      <select value={wizard.oltId} onChange={(e) => setWizard({ ...wizard, oltId: e.target.value })} className={selectCls}>
                        <option value="">Semua OLT (global)</option>
                        {hsgqOlts.map((o) => <option key={o.id} value={o.id}>{o.name} ({o.ip_address})</option>)}
                      </select>
                    </label>
                    <label className="space-y-1 text-sm sm:col-span-2">Deskripsi
                      <input value={wizard.description} onChange={(e) => setWizard({ ...wizard, description: e.target.value })} placeholder="Mis. Paket 10 Mbps untuk pelanggan rumahan" className={inputCls} />
                    </label>
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={wizard.isDefault} onChange={(e) => setWizard({ ...wizard, isDefault: e.target.checked })} />
                      Jadikan preset default untuk OLT ini
                    </label>
                  </div>
                )}
                {wizardStep === 1 && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="space-y-1 text-sm">PON (pisah koma, kosong = semua PON)
                      <input value={wizard.ponText} onChange={(e) => setWizard({ ...wizard, ponText: e.target.value })} placeholder="Mis. 1,2" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">Pola serial number (substring)
                      <input value={wizard.snPattern} onChange={(e) => setWizard({ ...wizard, snPattern: e.target.value })} placeholder="Mis. c0:d0" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">Pola nama ONU (substring)
                      <input value={wizard.namePattern} onChange={(e) => setWizard({ ...wizard, namePattern: e.target.value })} placeholder="Mis. SRI" className={inputCls} />
                    </label>
                    <p className="text-xs text-text-muted sm:col-span-2">Semua kondisi kosong = cocok ke semua ONU di OLT itu. Hati-hati: preset seperti itu akan menawarkan seluruh ONU. Kondisi tipe ONU (mis. 1ge3fe) belum didukung di MVP — tipe ONU belum tersimpan di database.</p>
                  </div>
                )}
                {wizardStep === 2 && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="space-y-1 text-sm">Pola nama (variabel {'{pppoe} {olt} {pon} {onu} {sn}'})
                      <input value={wizard.namingPattern} onChange={(e) => setWizard({ ...wizard, namingPattern: e.target.value })} placeholder="Mis. {pppoe} — kosong = jangan ubah nama" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">Zona (teks bebas, disimpan saja)
                      <input value={wizard.zone} onChange={(e) => setWizard({ ...wizard, zone: e.target.value })} placeholder="Mis. Zona 1" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">Speed download — kbps (128–1024000)
                      <input value={wizard.speedDown} onChange={(e) => setWizard({ ...wizard, speedDown: e.target.value.replace(/[^0-9]/g, '') })} placeholder="Mis. 10240 (= 10 Mbps)" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">Speed upload — kbps (128–1024000)
                      <input value={wizard.speedUp} onChange={(e) => setWizard({ ...wizard, speedUp: e.target.value.replace(/[^0-9]/g, '') })} placeholder="Mis. 5120 (= 5 Mbps)" className={inputCls} />
                    </label>
                    <label className="space-y-1 text-sm">VLAN ID (1–4094)
                      <input value={wizard.vlan} onChange={(e) => setWizard({ ...wizard, vlan: e.target.value.replace(/[^0-9]/g, '') })} placeholder="Mis. 100" className={inputCls} />
                    </label>
                    <p className="text-xs text-text-muted sm:col-span-2">Speed/VLAN diterapkan ke port 1 (GE utama pelanggan). Nama dipotong 26 karakter + UPPERCASE (cap HSGQ). Field yang dikosongkan = tidak diubah di perangkat.</p>
                  </div>
                )}
                {wizardStep === 3 && (
                  <div className="space-y-2 text-sm">
                    <div><span className="text-text-muted">Nama:</span> <strong>{wizard.name || '—'}</strong> {wizard.isDefault && <span className="rounded border border-noc-cyan/40 bg-noc-cyan/10 px-2 py-0.5 font-mono text-[.65rem] uppercase text-noc-cyan">Default</span>}</div>
                    {!wizardStep1Valid && <p className="text-xs text-noc-amber">Wajib diisi — kembali ke Langkah 1 dan isi Nama preset.</p>}
                    <div><span className="text-text-muted">OLT:</span> {wizard.oltId ? (hsgqOlts.find((o) => o.id === wizard.oltId)?.name || wizard.oltId) : 'Semua OLT (global)'}</div>
                    <div><span className="text-text-muted">Kondisi:</span> PON {wizard.ponText || 'semua'} · SN ~ {wizard.snPattern || '—'} · nama ~ {wizard.namePattern || '—'}</div>
                    <div><span className="text-text-muted">Template:</span> nama {wizard.namingPattern || '—'} · ↓ {wizard.speedDown ? fmtKbps(Number(wizard.speedDown)) : '—'} · ↑ {wizard.speedUp ? fmtKbps(Number(wizard.speedUp)) : '—'} · VLAN {wizard.vlan || '—'} · zona {wizard.zone || '—'}</div>
                    <p className="text-xs text-text-muted">Preset TIDAK langsung diterapkan ke ONU. Setelah disimpan, buka tab &ldquo;ONU Cocok&rdquo;, pilih ONU (maks 5), preview perintahnya, lalu terapkan secara manual.</p>
                  </div>
                )}
                {wizardError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-3 text-sm text-rose-200">{wizardError}</div>}
                <div className="flex justify-between">
                  <button disabled={wizardStep === 0 || wizardBusy} onClick={() => setWizardStep(wizardStep - 1)} className={btnCls}>← Kembali</button>
                  {wizardStep < 3
                    // Polish #16: "Lanjut" dari langkah 1 terkunci sampai Nama terisi.
                    ? <button disabled={wizardBusy || (wizardStep === 0 && !wizardStep1Valid)} onClick={nextWizardStep} className={btnPrimaryCls}>Lanjut →</button>
                    : <button disabled={wizardBusy || !wizardStep1Valid} onClick={saveWizard} className={btnPrimaryCls}>{wizardBusy ? 'Menyimpan…' : editingId ? 'Simpan Perubahan' : 'Simpan Preset'}</button>}
                </div>
              </div>
            )}

            <div className="overflow-auto rounded-md border border-white/10">
              <table className="w-full min-w-[760px] text-left text-sm">
                <thead className="sticky top-0 z-10 border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">
                  <tr><th className="px-4 py-3">Preset</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">Kondisi</th><th className="px-4 py-3">Template</th><th className="px-4 py-3">Aksi</th></tr>
                </thead>
                <tbody className="divide-y divide-white/[.04]">
                  {presetsLoading && !presets.length ? (
                    <tr><td colSpan={5} className="px-4 py-10 text-center text-text-muted">Memuat preset…</td></tr>
                  ) : presets.length === 0 ? (
                    <tr><td colSpan={5} className="px-4 py-10 text-center text-text-muted">Belum ada preset. Buat preset pertama di atas.</td></tr>
                  ) : presets.map((p) => (
                    <tr key={p.id} className="hover:bg-white/[.02]">
                      <td className="px-4 py-3">
                        <span className="font-medium">{p.name}</span>
                        {p.is_default && <span className="ml-2 rounded border border-noc-cyan/40 bg-noc-cyan/10 px-2 py-0.5 font-mono text-[.65rem] uppercase text-noc-cyan">Default</span>}
                        {p.description && <div className="text-xs text-text-muted">{p.description}</div>}
                      </td>
                      <td className="px-4 py-3">{p.olt_name || 'Semua OLT'}</td>
                      <td className="px-4 py-3 text-xs">{conditionsSummary(p)}</td>
                      <td className="px-4 py-3 text-xs">{templateSummary(p)}</td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-2">
                          <button onClick={() => { setMatchPresetId(p.id); setTab('match'); }} className={btnCls}>ONU Cocok</button>
                          <button onClick={() => openEditWizard(p)} className={btnCls}>Ubah</button>
                          <button onClick={() => deletePreset(p)} className={btnDangerCls}>Hapus</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* ============ TAB ONU COCOK ============ */}
        {tab === 'match' && (
          <div className="space-y-4">
            <div className="flex flex-col gap-3 rounded-md border border-white/10 bg-surface-1 p-4 sm:flex-row sm:items-end">
              <label className="flex-1 space-y-1 text-sm">Preset
                <select value={matchPresetId} onChange={(e) => { setMatchPresetId(e.target.value); setMatched([]); setSelected(new Set()); setPreview(null); setApplyResult(null); }} className={`${selectCls} w-full`}>
                  <option value="">— Pilih preset —</option>
                  {presets.map((p) => <option key={p.id} value={p.id}>{p.name}{p.olt_name ? ` (${p.olt_name})` : ' (global)'}</option>)}
                </select>
              </label>
              {selectedPreset && !selectedPreset.olt_id && (
                <label className="flex-1 space-y-1 text-sm">OLT (preset global — wajib pilih)
                  <select value={matchOltId} onChange={(e) => setMatchOltId(e.target.value)} className={`${selectCls} w-full`}>
                    <option value="">— Pilih OLT —</option>
                    {hsgqOlts.map((o) => <option key={o.id} value={o.id}>{o.name} ({o.ip_address})</option>)}
                  </select>
                </label>
              )}
              <button onClick={loadMatch} disabled={!matchPresetId || matchLoading} className={btnPrimaryCls}>{matchLoading ? 'Memuat…' : 'Lihat ONU Cocok'}</button>
            </div>
            {matchError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{matchError}</div>}
            {rebootMsg && <div className="rounded-md border border-white/10 bg-surface-2 p-4 text-sm">{rebootMsg}</div>}
            {matched.length > 0 && (
              <>
                <p className="text-sm text-text-muted">{matched.length} ONU cocok · {selected.size}/5 dipilih · centang ONU lalu tekan Preview (dry-run, tidak ada yang ditulis ke perangkat).</p>
                <div className="overflow-auto rounded-md border border-white/10">
                  <table className="w-full min-w-[760px] text-left text-sm">
                    <thead className="sticky top-0 z-10 border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">
                      <tr><th className="px-4 py-3">Pilih</th><th className="px-4 py-3">PON/ONU</th><th className="px-4 py-3">Nama</th><th className="px-4 py-3">Serial</th><th className="px-4 py-3">Status</th><th className="px-4 py-3">Nama hasil template</th><th className="px-4 py-3">Aksi</th></tr>
                    </thead>
                    <tbody className="divide-y divide-white/[.04]">
                      {matched.map((m) => (
                        <tr key={m.onu_id} className="hover:bg-white/[.02]">
                          <td className="px-4 py-3"><input type="checkbox" checked={selected.has(m.onu_id)} disabled={m.status !== 'online'} onChange={() => toggleSelect(m.onu_id)} aria-label={`Pilih ONU ${m.pon_label}:${m.onu_index}`} /></td>
                          <td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{m.pon_label}:{m.onu_index}</td>
                          <td className="px-4 py-3">{m.name || '—'}</td>
                          <td className="px-4 py-3 font-mono text-xs">{m.serial_number || '—'}</td>
                          <td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${m.status === 'online' ? 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20' : 'text-rose-300 bg-rose-400/10 border-rose-400/20'}`}>{m.status}</span></td>
                          <td className="px-4 py-3">{m.resolved_name || '—'}{m.note && <div className="text-xs text-text-muted">{m.note}</div>}</td>
                          <td className="px-4 py-3">
                            <button disabled={m.status !== 'online' || rebootBusy === m.onu_id} onClick={() => runReboot(m)} className={btnCls}>{rebootBusy === m.onu_id ? '…' : 'Reboot'}</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {/* Polish #17(a): lambatnya inheren (baca live dari perangkat,
                      5 perintah CLI per ONU + jeda setup) — progres jujur, jangan
                      mengarang angka yang lebih cepat. */}
                  <button onClick={runPreview} disabled={selectedIds.length === 0 || previewLoading} className={btnPrimaryCls}>{previewLoading ? 'Membaca konfigurasi live dari OLT…' : `Preview (${selectedIds.length} ONU)`}</button>
                  {previewLoading && <span className="text-xs text-text-muted">Membaca konfigurasi live dari perangkat — biasanya 30–60 detik untuk beberapa ONU (5 perintah CLI per ONU). Mohon tunggu.</span>}
                  {preview && (
                    <button onClick={() => setApplyConfirm(true)} disabled={applyBusy} className={btnDangerCls}>Terapkan ke {selectedIds.length} ONU</button>
                  )}
                </div>
              </>
            )}
            {previewError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{previewError}</div>}
            {preview && (
              <div className="space-y-3 rounded-md border border-white/10 bg-surface-1 p-4">
                <h2 className="text-base font-semibold">Preview (dry-run) — {preview.preset_name} @ {preview.olt_name}</h2>
                <p className="text-xs text-text-muted">Perintah di bawah ini AKAN dijalankan kalau kamu tekan &ldquo;Terapkan&rdquo;. Belum ada yang ditulis ke perangkat. Speed/VLAN hanya port 1.</p>
                {preview.warnings.map((w, i) => <div key={i} className="rounded-md border border-amber-400/20 bg-amber-400/10 p-3 text-sm text-amber-200">{w}</div>)}
                {preview.onus.map((o) => (
                  <div key={o.onu_id} className="rounded-md border border-white/10 p-3">
                    <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
                      <strong>{o.pon_label}:{o.onu_index}</strong>
                      <span className="text-text-muted">{o.onu_name || '—'}</span>
                      {o.skipped && <span className="rounded border border-amber-400/20 bg-amber-400/10 px-2 py-0.5 font-mono text-[.65rem] uppercase text-amber-300">Dilewati: {o.skip_reason}</span>}
                    </div>
                    {!o.skipped && (
                      <>
                        <pre className="overflow-auto rounded bg-black/40 p-3 font-mono text-xs leading-relaxed">{o.commands.length ? `interface onu ${o.pon_label}:${o.onu_index}\n${o.commands.join('\n')}\nexit\nsave` : '(tidak ada perubahan — template kosong untuk ONU ini)'}</pre>
                        <div className="mt-2 overflow-auto rounded bg-black/20 p-3">
                          <ConfigDiffTable before={o.before} after={o.after} />
                        </div>
                      </>
                    )}
                  </div>
                ))}
                {applyConfirm && (
                  <div className="rounded-md border border-rose-400/40 bg-rose-400/10 p-4">
                    <p className="mb-3 text-sm"><strong>Yakin terapkan preset &ldquo;{preview.preset_name}&rdquo; ke {selectedIds.length} ONU di {preview.olt_name}?</strong> Perintah di atas akan ditulis ke perangkat lalu di-save. Verifikasi sesudah tulis akan membaca ulang konfigurasi; kalau tidak sesuai, hasilnya failed-verify (bukan berhasil).</p>
                    <div className="flex gap-2">
                      <button onClick={runApply} disabled={applyBusy} className={btnDangerCls}>{applyBusy ? 'Menerapkan…' : `Ya, terapkan ke ${selectedIds.length} ONU`}</button>
                      <button onClick={() => setApplyConfirm(false)} disabled={applyBusy} className={btnCls}>Batal</button>
                    </div>
                  </div>
                )}
              </div>
            )}
            {applyError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{applyError}</div>}
            {applyResult && (
              <div className="space-y-3 rounded-md border border-white/10 bg-surface-1 p-4">
                <h2 className="text-base font-semibold">Hasil Apply — {applyResult.preset_name} @ {applyResult.olt_name}</h2>
                <p className="text-sm">Diterapkan: <strong className="text-emerald-300">{applyResult.applied}</strong> · Gagal: <strong className="text-rose-300">{applyResult.failed}</strong> · Dilewati: <strong className="text-amber-300">{applyResult.skipped}</strong></p>
                <div className="overflow-auto rounded-md border border-white/10">
                  <table className="w-full min-w-[640px] text-left text-sm">
                    <thead className="border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">
                      <tr><th className="px-4 py-3">PON/ONU</th><th className="px-4 py-3">Hasil</th><th className="px-4 py-3">Perintah</th><th className="px-4 py-3">Error</th></tr>
                    </thead>
                    <tbody className="divide-y divide-white/[.04]">
                      {applyResult.results.map((r) => (
                        <tr key={r.onu_id} className="hover:bg-white/[.02]">
                          <td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.pon_label}:{r.onu_index}</td>
                          <td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${resultClass[r.result] || ''}`}>{r.result}</span></td>
                          <td className="px-4 py-3 font-mono text-xs">{r.commands.join(' · ') || '—'}</td>
                          <td className="px-4 py-3 text-xs text-rose-200/80">{r.error || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {/* ============ TAB RIWAYAT ============ */}
        {tab === 'audit' && (
          <div className="space-y-4">
            <div className="flex gap-2">
              <select value={auditResult} onChange={(e) => setAuditResult(e.target.value)} className={selectCls}>
                <option value="all">Semua hasil</option>
                <option value="applied">Diterapkan</option>
                <option value="failed">Gagal</option>
                <option value="failed-verify">Gagal verifikasi</option>
                <option value="skipped">Dilewati</option>
              </select>
              <button onClick={loadAudit} className={btnCls}>Refresh</button>
            </div>
            {auditError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{auditError}</div>}
            <div className="overflow-auto rounded-md border border-white/10">
              <table className="w-full min-w-[900px] text-left text-sm">
                <thead className="sticky top-0 z-10 border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">
                  <tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">Preset</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">PON/ONU</th><th className="px-4 py-3">Aksi</th><th className="px-4 py-3">Hasil</th><th className="px-4 py-3">Detail / Error</th><th className="px-4 py-3">Oleh</th></tr>
                </thead>
                <tbody className="divide-y divide-white/[.04]">
                  {auditLoading && !auditRows.length ? (
                    <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat riwayat…</td></tr>
                  ) : auditRows.length === 0 ? (
                    <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Belum ada riwayat provisioning.</td></tr>
                  ) : auditRows.map((r) => (
                    <tr key={r.id} className="hover:bg-white/[.02]">
                      {/* Polish #12: toLocaleString('id-ID') tanpa opsi = "4/12/2026, 10.24.00" (tanpa nol di depan). */}
                      <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{formatDateTimeId(r.created_at)}</td>
                      <td className="px-4 py-3">{r.preset_name || '—'}</td>
                      <td className="px-4 py-3">{r.olt_name || '—'}</td>
                      <td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.pon_label ? `${r.pon_label}:${r.onu_index}` : '—'}<div className="text-text-muted">{r.onu_name || ''}</div></td>
                      <td className="px-4 py-3 font-mono text-xs">{r.action}</td>
                      <td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${resultClass[r.result] || ''}`}>{r.result}</span></td>
                      <td className="max-w-[320px] px-4 py-3 text-xs">
                        {r.detail?.commands ? <div className="font-mono">{(r.detail.commands as string[]).join(' · ')}</div> : null}
                        {r.error && <div className="text-rose-200/80">{r.error}</div>}
                        {!r.detail?.commands && !r.error && '—'}
                      </td>
                      <td className="px-4 py-3 text-xs">{r.performed_by || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </MainLayout>
  );
}
