import { useMemo } from 'react';
import { create } from 'zustand';
import {
  applyBranding,
  useBranding,
  useBrandingStore,
  type Branding,
} from './branding';

export type Language = 'id' | 'en';

export interface Translations {
  // Common & Branding
  brandTitle: string;
  brandSubtitle: string;
  langIndonesian: string;
  langEnglish: string;
  live: string;
  synced: string;
  disconnected: string;
  active: string;
  online: string;
  offline: string;
  warning: string;
  critical: string;
  veryCritical: string;
  normal: string;
  unknown: string;

  // Nav
  navDashboard: string;
  navAlarms: string;
  navOlt: string;
  navSettings: string;

  // Topbar
  liveMonitoring: string;
  serverTime: string;
  roleAdmin: string;
  roleViewer: string;
  logout: string;

  // Dashboard
  dashboardTitle: string;
  dashboardSubtitle: string;
  kpiTotalOlt: string;
  kpiOltSubtitle: string;
  kpiPonPorts: string;
  kpiPonSubtitle: string;
  kpiTotalOnu: string;
  kpiOnuSubtitle: string;
  kpiActiveAlarms: string;
  kpiAlarmSubtitle: string;
  kpiOpticalHealth: string;
  kpiOpticalSubtitle: string;
  kpiTotalTraffic: string;
  kpiTrafficSubtitle: string;
  trafficDownload: string;
  trafficUpload: string;

  // Dashboard (Gemini redesign)
  toolbarPolling: string;
  toolbarLastUpdated: string;
  toolbarRefresh: string;
  toolbarRefreshing: string;
  groupAllAreas: string;
  kpiWeakOnu: string;
  kpiWeakOnuSub: string;
  kpiWeakCritical: string;
  kpiWeakNote: string;
  kpiAlarmUnacked: string;
  alarmPriorityTitle: string;
  alarmTableTitle: string;
  alarmAckMark: string;
  alarmColTime: string;
  alarmColOltPon: string;
  alarmColDevice: string;
  alarmColMessage: string;
  weakOnuThreshold: string;
  weakOnuColId: string;
  trafficTrendTitle: string;
  trafficTrendSubtitle: string;
  trafficPerOltTitle: string;
  trafficPerOltSubtitle: string;
  alarmPerOltTitle: string;
  alarmPerOltSubtitle: string;
  alarmPerOltEmpty: string;
  fleetShownOfTotal: string;
  fleetColArea: string;
  fleetColWeakOnu: string;
  mapTitle: string;
  mapSubtitle: string;
  mapResetFilter: string;
  mapBackboneStatus: string;
  mapCoreBackbone: string;
  mapAreas: string;
  onuStatusTitle: string;
  onuStatusSubtitle: string;

  // Charts
  rxDistributionTitle: string;
  rxDistributionSubtitle: string;
  opticalHealthTitle: string;
  opticalHealthSubtitle: string;
  totalSubscribers: string;

  // OLT Fleet Table
  oltFleetTitle: string;
  colOltName: string;
  colStatus: string;
  colIp: string;
  colPon: string;
  colOnuTotal: string;
  colTraffic: string;
  colCpuRam: string;
  colTemp: string;
  colUptime: string;
  colAction: string;
  btnDetail: string;

  // OLT Inventory Page
  oltPageTitle: string;
  oltPageSubtitle: string;
  oltSearchLabel: string;
  oltSearchPlaceholder: string;
  oltFilterStatus: string;
  oltFilterVendor: string;
  oltVendorAll: string;
  oltFilterGroup: string;
  oltGroupAll: string;
  oltGroupUngrouped: string;
  oltGroupFormLabel: string;
  oltGroupFormHint: string;
  colGroup: string;
  groupScopeLabel: string;
  groupScopeAllOption: string;
  groupScopeBadge: string;
  groupBreakdownTitle: string;
  groupBreakdownSubtitle: string;
  groupCountNote: string;
  groupDeviceCount: string;
  oltInventoryTitle: string;
  oltShownOfTotal: string;
  oltNoMatch: string;
  oltNoMatchHint: string;
  oltResetFilters: string;
  oltSortBy: string;
  colVendor: string;
  colAlarms: string;

  // Live Alarm Feed
  alarmFeedTitle: string;
  noActiveAlarms: string;

  // Worst ONU Card
  worstOnuTitle: string;
  worstOnuBadge: string;
  worstOnuSubtitle: string;
  colRank: string;
  colOnuName: string;
  colSerial: string;
  colLocation: string;
  colRxPower: string;
  colOnuTraffic: string;

  // OLT Detail Page
  backToFleet: string;
  oltDetailTitle: string;
  hardwareMetrics: string;
  metricCpu: string;
  metricRam: string;
  metricTemp: string;
  metricRatio: string;
  metricOltTraffic: string;
  metricTrafficPeak: string;
  uplinkTitle: string;
  uplinkSubtitle: string;
  ponTrafficTitle: string;
  ponTrafficSubtitle: string;
  ponTrafficUnavailable: string;
  gponCapacity: string;
  ponBreakdownTitle: string;
  ponClickHint: string;
  colPonPort: string;
  colPonOnline: string;
  colPonOffline: string;
  colPonLowRx: string;
  colPonTraffic: string;
  colLastPoll: string;
  onuSubscribersTitle: string;
  colOnuId: string;
  colTxPower: string;
  colOltRx: string;
  colDistance: string;
  colLastSeen: string;

  // Alarms Page
  alarmsTitle: string;
  alarmsSubtitle: string;
  tabAll: string;
  tabActive: string;
  tabCritical: string;
  tabWarning: string;
  tabAcknowledged: string;
  tabClosed: string;
  colSeverity: string;
  colTarget: string;
  colAlarmType: string;
  colMessage: string;
  colCreatedAt: string;
  btnAck: string;
  btnClose: string;
  alarmAckSuccess: string;
  alarmCloseSuccess: string;

  // Settings Page
  settingsTitle: string;
  settingsSubtitle: string;
  tabProvisionOlt: string;
  tabThresholds: string;
  tabPolling: string;
  tabTelegram: string;
  tabPassword: string;
  changePasswordTitle: string;
  changePasswordSubtitle: string;
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
  passwordMinLength: string;
  passwordMismatch: string;
  passwordSameAsOld: string;
  passwordChanged: string;
  tabUsers: string;
  tabAutoNaming: string;
  autoNamingTitle: string;
  autoNamingSubtitle: string;
  autoNamingEnabled: string;
  autoNamingEnabledHint: string;
  autoNamingInterval: string;
  autoNamingMaxPerOlt: string;
  autoNamingLastRun: string;
  autoNamingNeverRun: string;
  autoNamingSnapshots: string;
  autoNamingSnapshotFresh: string;
  autoNamingSnapshotStale: string;
  autoNamingSaveBroken: string;
  autoNamingWarning: string;
  tabAutoApply: string;
  autoApplyTitle: string;
  autoApplySubtitle: string;
  autoApplyNameRecon: string;
  autoApplyNameReconHint: string;
  autoApplyPruning: string;
  autoApplyPruningHint: string;
  autoApplyLastRun: string;
  autoApplyNeverRun: string;
  autoApplyDryRun: string;
  autoApplyApplied: string;
  autoApplyUpdated: string;
  autoApplyDeleted: string;
  autoApplyCandidates: string;
  userManagementTitle: string;
  userManagementSubtitle: string;
  userListTitle: string;
  userAddTitle: string;
  userUsername: string;
  userRole: string;
  userRoleAdmin: string;
  userRoleViewer: string;
  userCreatedAt: string;
  userDelete: string;
  userYou: string;
  userDeleteConfirm: string;
  userAdded: string;
  userDeleted: string;
  userUsernameRequired: string;
  wizTitle: string;
  wizSubtitle: string;
  wizStepBasic: string;
  wizStepAccess: string;
  wizStepResult: string;
  wizStepReview: string;
  wizName: string;
  wizIp: string;
  wizProtocol: string;
  wizPort: string;
  wizUsername: string;
  wizPassword: string;
  wizCommunity: string;
  wizSnmpSupplement: string;
  wizSnmpSupplementHint: string;
  wizTestBtn: string;
  wizTesting: string;
  wizReachable: string;
  wizUnreachable: string;
  wizVendor: string;
  wizFirmware: string;
  wizModel: string;
  wizSupported: string;
  wizUnsupported: string;
  wizUnsupportedNote: string;
  wizBack: string;
  wizNext: string;
  wizSave: string;
  wizSaving: string;
  wizSuccess: string;
  wizViewOlt: string;
  wizInvalidIp: string;
  wizRequired: string;
  wizTestFirst: string;
  wizVendorManual: string;
  telegramTitle: string;
  telegramSubtitle: string;
  telegramBotToken: string;
  telegramChatId: string;
  telegramThreadId: string;
  telegramTriggers: string;
  telegramOnCritical: string;
  telegramOnWarning: string;
  telegramOnRecovery: string;
  telegramOnOltOffline: string;
  telegramTestBtn: string;
  telegramTesting: string;
  telegramPreviewTitle: string;
  telegramSentBadge: string;
  telegramResendBtn: string;
  adminNotice: string;
  saveSettings: string;
  saving: string;
  savedSuccess: string;

  // Login Page
  loginTitle: string;
  loginSubtitle: string;
  labelUsername: string;
  labelPassword: string;
  btnLogin: string;
  loggingIn: string;

  // Relative time (dipakai util timeAgo)
  timeNever: string;
  timeJustNow: string;
  timeAgoSuffix: string;
  timeUnitSec: string;
  timeUnitMin: string;
  timeUnitHour: string;
  timeUnitDay: string;

  // Chart & telemetry shared labels
  loadingTelemetry: string;
  chartTime: string;
  chartTotal: string;
  chartDegraded: string;
  chartPeak24h: string;
  chartLast24h: string;
  chartRealtime: string;
  chartAggregateAll: string;
  chartNoData: string;
  chartCurrent: string;
  labelDown: string;
  labelUp: string;
  labelOfTotal: string;
  labelHealthy: string;

  // Rx distribution chart
  rxMeasuredOnu: string;
  rxBucketOnu: string;
  rxThresholdLine: string;

  // PON traffic breakdown
  ponTotalDown: string;
  ponTotalUp: string;
  ponActiveSubscribers: string;

  // Uplink card
  uplinkInbound: string;
  uplinkOutbound: string;
  uplinkUtilization: string;
  uplinkChartLabel: string;
  uplinkStandby: string;
  uplinkFullDuplex: string;

  // OLT detail page
  oltNotFound: string;
  noOnuData: string;
  onuConnectedUnit: string;
  ponPortsUnit: string;
  uptimeSubtitle: string;
  metricCpuSubtitle: string;
  metricRamSubtitle: string;
  metricTempSubtitle: string;

  // OLT edit / delete
  editOlt: string;
  deleteOlt: string;
  editOltTitle: string;
  deleteOltTitle: string;
  deleteOltConfirm: string;
  deleteOltWarning: string;
  cancel: string;
  confirmDelete: string;
  deleting: string;
  oltUpdated: string;
  oltDeleted: string;
  sshPasswordKeepHint: string;
  snmpCommunityKeepHint: string;

  // Accessibility landmarks & assistive labels
  skipToContent: string;
  landmarkMainNav: string;
  landmarkMainContent: string;
  openMenu: string;
  closeMenu: string;
  languageSwitcher: string;

  // Wallboard (view mode) — big-screen NOC display
  navWallboard: string;
  wallboardTitle: string;
  wallEnter: string;
  wallExit: string;
  wallFullscreen: string;
  wallFullscreenExit: string;
  wallFullscreenBlocked: string;
  wallUpdated: string;
  wallDataAsOf: string;
  wallTrafficTitle: string;
  wallFleetTitle: string;
  wallAlarmTitle: string;
  wallOpticalTitle: string;
  wallWorstRxLabel: string;
  wallAllClear: string;

  // Audit — Penamaan Otomatis ONU (tab baru di halaman Audit)
  auditPollingTab: string;
  auditAutoNamingTab: string;
  auditAutoNamingTitle: string;
  auditAutoNamingSubtitle: string;
  auditNamingShown: string;
  auditNamingRenamed: string;
  auditNamingFailed: string;
  auditNamingSaveFailed: string;
  auditNamingReconstructed: string;
  auditNamingSource: string;
  auditNamingAllSources: string;
  auditNamingAllStatuses: string;
  auditNamingSearch: string;
  auditNamingSearchPlaceholder: string;
  auditNamingOldName: string;
  auditNamingNewName: string;
  auditNamingPonOnu: string;
  auditNamingSave: string;
  auditNamingNoRows: string;
  auditNamingLoading: string;
  auditNamingLoadError: string;
}


const idTranslations: Translations = {
  // Common & Branding
  // {app} / {company} adalah placeholder merek — diganti dengan nilai
  // dari /api/branding di useTranslation()/getTranslations() (white-label).
  brandTitle: '{app}',
  brandSubtitle: 'Monitoring OLT & GPON',
  langIndonesian: 'Bahasa Indonesia',
  langEnglish: 'English',
  live: 'LIVE',
  synced: 'Sinkron',
  disconnected: 'Terputus',
  active: 'Aktif',
  online: 'Online',
  offline: 'Offline',
  warning: 'Peringatan',
  critical: 'Kritis',
  veryCritical: 'Sangat Kritis',
  normal: 'Normal',
  unknown: 'Tidak Diketahui',

  // Nav
  navDashboard: 'Dashboard',
  navAlarms: 'Alarm',
  navOlt: 'Perangkat OLT',
  navSettings: 'Pengaturan',

  // Topbar
  liveMonitoring: 'Monitoring Live',
  serverTime: 'Waktu Server',
  roleAdmin: 'Administrator',
  roleViewer: 'Operator NOC',
  logout: 'Keluar',

  // Dashboard
  dashboardTitle: 'Dashboard NOC',
  dashboardSubtitle: 'Pantauan real-time OLT GPON dan ONU pelanggan {company}',
  kpiTotalOlt: 'Total OLT',
  kpiOltSubtitle: 'OLT terpasang di jaringan',
  kpiPonPorts: 'Total Port PON',
  kpiPonSubtitle: 'port PON aktif',
  kpiTotalOnu: 'Total ONU',
  kpiOnuSubtitle: 'ONU pelanggan terdaftar',
  kpiActiveAlarms: 'Alarm Aktif',
  kpiAlarmSubtitle: 'belum ditangani',
  kpiOpticalHealth: 'Kesehatan Optik',
  kpiOpticalSubtitle: 'ONU di rentang aman',
  kpiTotalTraffic: 'Total Trafik',
  kpiTrafficSubtitle: 'Gabungan throughput semua OLT',
  trafficDownload: 'Download',
  trafficUpload: 'Upload',

  // Dashboard (Gemini redesign)
  toolbarPolling: 'Polling 60 dtk',
  toolbarLastUpdated: 'Terakhir diperbarui',
  toolbarRefresh: 'Muat Ulang',
  toolbarRefreshing: 'Memuat ulang…',
  groupAllAreas: 'Semua Area',
  kpiWeakOnu: 'ONU Sinyal Lemah',
  kpiWeakOnuSub: 'Rx < -25 dBm',
  kpiWeakCritical: 'Kritis (< -27 dBm)',
  kpiWeakNote: 'Perlu pengecekan redaman optik',
  kpiAlarmUnacked: 'Belum di-ACK',
  alarmPriorityTitle: 'Yang Bermasalah Sekarang',
  alarmTableTitle: 'Alarm Terbaru',
  alarmAckMark: 'Tandai',
  alarmColTime: 'Waktu',
  alarmColOltPon: 'OLT / Port',
  alarmColDevice: 'Perangkat / ONU',
  alarmColMessage: 'Keterangan Gangguan',
  weakOnuThreshold: 'Ambang batas: -25,0 dBm',
  weakOnuColId: 'ID ONU / SN',
  trafficTrendTitle: 'Throughput & Tren Traffic (24 Jam)',
  trafficTrendSubtitle: 'Agregat trafik Download & Upload seluruh OLT',
  trafficPerOltTitle: 'Traffic per OLT Tertinggi',
  trafficPerOltSubtitle: 'Beban Download / Upload real-time',
  alarmPerOltTitle: 'Alarm per OLT',
  alarmPerOltSubtitle: 'OLT dengan jumlah alarm aktif terbanyak',
  alarmPerOltEmpty: 'Tidak ada alarm aktif di area ini.',
  fleetShownOfTotal: 'Menampilkan {shown} dari {total} OLT',
  fleetColArea: 'Area / POP',
  fleetColWeakOnu: 'ONU Lemah',
  mapTitle: 'Peta Skematik POP & OLT',
  mapSubtitle: 'Klik POP untuk memfilter area dashboard',
  mapResetFilter: 'Reset Filter POP',
  mapBackboneStatus: 'Status Link Backbone',
  mapCoreBackbone: 'Core Backbone',
  mapAreas: 'Area POP',
  onuStatusTitle: 'Status ONU',
  onuStatusSubtitle: 'Komposisi status koneksi ONU',

  // Charts
  rxDistributionTitle: 'Sebaran Daya Optik Rx (dBm)',
  rxDistributionSubtitle: 'Level daya terima seluruh ONU per rentang',
  opticalHealthTitle: 'Kesehatan Optik ONU',
  opticalHealthSubtitle: 'Komposisi kualitas sinyal pelanggan',
  totalSubscribers: 'Total ONU',

  // OLT Fleet Table
  oltFleetTitle: 'Status Perangkat OLT',
  colOltName: 'Nama OLT',
  colStatus: 'Status',
  colIp: 'Alamat IP',
  colPon: 'PON',
  colOnuTotal: 'ONU (On/Total)',
  colTraffic: 'Trafik (Down/Up)',
  colCpuRam: 'CPU / RAM',
  colTemp: 'Suhu',
  colUptime: 'Uptime',
  colAction: 'Aksi',
  btnDetail: 'Detail',

  // OLT Inventory Page
  oltPageTitle: 'Perangkat OLT',
  oltPageSubtitle: 'Inventaris menyeluruh armada OLT {company}',
  oltSearchLabel: 'Cari perangkat',
  oltSearchPlaceholder: 'Nama, vendor, atau alamat IP…',
  oltFilterStatus: 'Status Perangkat',
  oltFilterVendor: 'Vendor',
  oltVendorAll: 'Semua Vendor',
  oltFilterGroup: 'Grup Site',
  oltGroupAll: 'Semua Grup',
  oltGroupUngrouped: 'Tanpa Grup',
  oltGroupFormLabel: 'Grup Site',
  oltGroupFormHint: 'Kelompokkan per wilayah, mis. Klaten atau Kebumen.',
  colGroup: 'Grup',
  groupScopeLabel: 'Tampilkan data',
  groupScopeAllOption: 'Semua Grup (Seluruh Armada)',
  groupScopeBadge: 'Grup',
  groupBreakdownTitle: 'Ringkasan per Grup Site',
  groupBreakdownSubtitle: 'Klik grup untuk memfokuskan dasbor',
  groupCountNote: 'Angka grup = counter PON terakhir di-polling; total ONU terdaftar lihat kartu KPI.',
  groupDeviceCount: 'OLT',
  oltInventoryTitle: 'Daftar Perangkat OLT',
  oltShownOfTotal: 'ditampilkan dari',
  oltNoMatch: 'Tidak ada perangkat yang cocok',
  oltNoMatchHint: 'Coba ubah kata kunci atau reset filter.',
  oltResetFilters: 'Reset filter',
  oltSortBy: 'Urutkan menurut',
  colVendor: 'Vendor',
  colAlarms: 'Alarm',

  // Live Alarm Feed
  alarmFeedTitle: 'Alarm Masuk (Live)',
  noActiveAlarms: 'Tidak ada alarm aktif',

  // Worst ONU Card
  worstOnuTitle: 'ONU Sinyal Terlemah (Rx)',
  worstOnuBadge: 'Perlu Ditindak',
  worstOnuSubtitle: 'ONU dengan sinyal optik paling lemah beserta beban trafiknya',
  colRank: 'No',
  colOnuName: 'Nama ONU',
  colSerial: 'Serial ONU',
  colLocation: 'OLT / PON',
  colRxPower: 'Rx Power',
  colOnuTraffic: 'Trafik',

  // OLT Detail Page
  backToFleet: '← Kembali ke Daftar OLT',
  oltDetailTitle: 'Detail Perangkat OLT',
  hardwareMetrics: 'Metrik Hardware & Performa',
  metricCpu: 'Beban CPU',
  metricRam: 'Penggunaan RAM',
  metricTemp: 'Suhu Board',
  metricRatio: 'Rasio ONU Online',
  metricOltTraffic: 'Total Trafik OLT',
  metricTrafficPeak: 'Puncak Throughput',
  uplinkTitle: 'Trafik Uplink & Port SFP+',
  uplinkSubtitle: 'Throughput uplink ke core network',
  ponTrafficTitle: 'Trafik & Utilisasi Port PON',
  ponTrafficSubtitle: 'Throughput tiap port PON (kapasitas GPON 2.5 Gbps)',
  ponTrafficUnavailable: 'Trafik per-PON tidak tersedia untuk perangkat ini',
  gponCapacity: 'Kapasitas GPON',
  ponBreakdownTitle: 'Rincian Port PON',
  ponClickHint: 'Klik baris PON untuk lihat daftar ONU pelanggan',
  colPonPort: 'Port PON',
  colPonOnline: 'Online',
  colPonOffline: 'Offline',
  colPonLowRx: 'Rx Lemah',
  colPonTraffic: 'Trafik Port (Down/Up)',
  colLastPoll: 'Polling Terakhir',
  onuSubscribersTitle: 'Daftar ONU Terhubung —',
  colOnuId: 'ONU ID',
  colTxPower: 'Tx Power',
  colOltRx: 'Rx di OLT',
  colDistance: 'Jarak',
  colLastSeen: 'Terakhir Aktif',

  // Alarms Page
  alarmsTitle: 'Pusat Alarm & Insiden',
  alarmsSubtitle: 'Pantauan dan penanganan alarm OLT & ONU',
  tabAll: 'Semua',
  tabActive: 'Aktif',
  tabCritical: 'Kritis (SEV-1)',
  tabWarning: 'Peringatan (SEV-2)',
  tabAcknowledged: 'Ditangani',
  tabClosed: 'Selesai',
  colSeverity: 'Severity',
  colTarget: 'Perangkat',
  colAlarmType: 'Jenis Gangguan',
  colMessage: 'Keterangan',
  colCreatedAt: 'Waktu Kejadian',
  btnAck: 'Ack',
  btnClose: 'Selesaikan',
  alarmAckSuccess: 'Alarm ditandai sedang ditangani',
  alarmCloseSuccess: 'Alarm ditandai selesai',

  // Settings Page
  settingsTitle: 'Pengaturan Sistem',
  settingsSubtitle: 'Atur perangkat OLT, ambang batas optik, dan interval polling',
  tabProvisionOlt: 'Tambah OLT',
  tabThresholds: 'Ambang Batas Optik',
  tabPolling: 'Interval Polling',
  tabTelegram: 'Notifikasi Telegram',
  tabPassword: 'Ganti Password',
  changePasswordTitle: 'Ganti Password',
  changePasswordSubtitle: 'Ubah password akun yang sedang login. Setelah berhasil, Anda akan diminta login ulang.',
  currentPassword: 'Password Saat Ini',
  newPassword: 'Password Baru',
  confirmPassword: 'Konfirmasi Password Baru',
  passwordMinLength: 'Minimal 8 karakter',
  passwordMismatch: 'Password baru dan konfirmasi tidak cocok',
  passwordSameAsOld: 'Password baru harus berbeda dari password saat ini',
  passwordChanged: 'Password berhasil diubah. Silakan login ulang dengan password baru.',
  tabUsers: 'Pengguna',
  tabAutoNaming: 'Penamaan Otomatis',
  autoNamingTitle: 'Penamaan Otomatis ONU',
  autoNamingSubtitle: 'Poller otomatis yang menamai ONU placeholder dari data PPPoE. Hanya nama placeholder/kosong yang disentuh, hanya ONU online, hanya match yang yakin.',
  autoNamingEnabled: 'Aktifkan penamaan otomatis',
  autoNamingEnabledHint: 'Kalau aktif, poller akan me-rename ONU placeholder secara otomatis setiap interval. Nonaktifkan untuk menghentikan.',
  autoNamingInterval: 'Interval antar siklus',
  autoNamingMaxPerOlt: 'Maks. rename per OLT per siklus',
  autoNamingLastRun: 'Siklus terakhir',
  autoNamingNeverRun: 'Belum pernah jalan',
  autoNamingSnapshots: 'Snapshot PPPoE',
  autoNamingSnapshotFresh: 'Segar',
  autoNamingSnapshotStale: 'Basi/hilang',
  autoNamingSaveBroken: 'OLT yang save-nya gagal (penamaan otomatis dimatikan untuk OLT ini)',
  autoNamingWarning: 'Perhatian: mengaktifkan fitur ini akan mengubah nama ONU di OLT secara otomatis. Jalankan pilot di satu OLT dulu dan periksa hasilnya sebelum mengaktifkan untuk seluruh fleet.',
  tabAutoApply: 'Otomatisasi',
  autoApplyTitle: 'Otomatisasi Terjadwal',
  autoApplySubtitle: 'Saklar auto-apply untuk dua loop terjadwal. Perubahan langsung berlaku di siklus berikutnya — tidak perlu restart backend.',
  autoApplyNameRecon: 'Rekonsiliasi nama otomatis',
  autoApplyNameReconHint: 'Kalau aktif, setiap 6 jam nama lengkap dari web perangkat disalin ke database. Tidak mengubah perangkat.',
  autoApplyPruning: 'Pruning otomatis',
  autoApplyPruningHint: 'Kalau aktif, setiap 1 jam baris ONU yang sudah tidak ada di perangkat dihapus dari database (dengan backup).',
  autoApplyLastRun: 'Siklus terakhir',
  autoApplyNeverRun: 'Belum pernah jalan',
  autoApplyDryRun: 'Dry-run (tidak ada yang diubah)',
  autoApplyApplied: 'Apply',
  autoApplyUpdated: 'nama diperbarui',
  autoApplyDeleted: 'baris dihapus',
  autoApplyCandidates: 'kandidat',
  userManagementTitle: 'Kelola Pengguna',
  userManagementSubtitle: 'Tambah atau hapus akun yang bisa login ke {app}. Hanya admin yang bisa mengelola pengguna.',
  userListTitle: 'Pengguna Saat Ini',
  userAddTitle: 'Tambah Pengguna',
  userUsername: 'Username',
  userRole: 'Peran',
  userRoleAdmin: 'Administrator',
  userRoleViewer: 'Viewer (hanya lihat)',
  userCreatedAt: 'Dibuat',
  userDelete: 'Hapus',
  userYou: '(Anda)',
  userDeleteConfirm: 'Yakin ingin menghapus pengguna',
  userAdded: 'Pengguna berhasil ditambahkan.',
  userDeleted: 'Pengguna berhasil dihapus.',
  userUsernameRequired: 'Username wajib diisi',
  wizTitle: 'Tambah OLT — Wizard',
  wizSubtitle: 'Daftarkan OLT baru ke {app} dalam 4 langkah: info dasar, tes koneksi, hasil, simpan.',
  wizStepBasic: 'Info Dasar',
  wizStepAccess: 'Akses & Tes',
  wizStepResult: 'Hasil Tes',
  wizStepReview: 'Simpan',
  wizName: 'Nama OLT',
  wizIp: 'Alamat IP',
  wizProtocol: 'Protokol Akses',
  wizPort: 'Port',
  wizUsername: 'Username',
  wizPassword: 'Password',
  wizCommunity: 'Community String',
  wizSnmpSupplement: 'Tambah SNMP sebagai pelengkap',
  wizSnmpSupplementHint: 'SNMP dipakai untuk info tambahan (uplink, trafik) saat polling.',
  wizTestBtn: 'Tes Koneksi',
  wizTesting: 'Menguji koneksi...',
  wizReachable: 'Terjangkau',
  wizUnreachable: 'Tidak Terjangkau',
  wizVendor: 'Vendor Terdeteksi',
  wizFirmware: 'Firmware',
  wizModel: 'Model',
  wizSupported: 'Didukung — OLT ini bisa dipantau.',
  wizUnsupported: 'Vendor belum didukung',
  wizUnsupportedNote: 'Vendor terdeteksi tapi kolektornya belum tersedia. OLT tetap bisa didaftarkan; polling akan aktif setelah kolektor vendor ini ditambahkan.',
  wizBack: 'Kembali',
  wizNext: 'Lanjutkan',
  wizSave: 'Simpan OLT',
  wizSaving: 'Menyimpan...',
  wizSuccess: 'OLT berhasil didaftarkan! Polling dimulai otomatis pada siklus berikutnya.',
  wizViewOlt: 'Lihat OLT',
  wizInvalidIp: 'Alamat IP tidak valid',
  wizRequired: 'Wajib diisi',
  wizTestFirst: 'Tes koneksi dulu sebelum menyimpan.',
  wizVendorManual: 'Vendor (terdeteksi otomatis, bisa diubah)',
  telegramTitle: 'Integrasi Bot Telegram NOC',
  telegramSubtitle: 'Kirim notifikasi otomatis ke grup atau channel Telegram saat ada gangguan',
  telegramBotToken: 'Bot Token API',
  telegramChatId: 'Chat ID / Grup ID',
  telegramThreadId: 'Message Thread ID (opsional, untuk topik forum)',
  telegramTriggers: 'Pemicu Notifikasi',
  telegramOnCritical: 'Kirim saat alarm kritis SEV-1 (LOS / redaman ekstrem)',
  telegramOnWarning: 'Kirim saat alarm peringatan SEV-2 (redaman mendekati batas)',
  telegramOnRecovery: 'Kirim notifikasi saat perangkat kembali normal',
  telegramOnOltOffline: 'Kirim langsung saat OLT tidak bisa dihubungi',
  telegramTestBtn: 'Kirim Tes Notifikasi',
  telegramTesting: 'Mengirim...',
  telegramPreviewTitle: 'Contoh Format Pesan Telegram',
  telegramSentBadge: 'Terkirim ke Telegram',
  telegramResendBtn: 'Kirim Ulang ke Telegram',
  adminNotice: 'Hanya akun Administrator yang bisa mengubah pengaturan.',
  saveSettings: 'Simpan Konfigurasi',
  saving: 'Menyimpan...',
  savedSuccess: 'Pengaturan berhasil disimpan.',

  // Login Page
  loginTitle: 'Masuk ke {app}',
  loginSubtitle: 'Panel Monitoring Jaringan Akses FTTH {company}',
  labelUsername: 'Username',
  labelPassword: 'Password',
  btnLogin: 'Masuk',
  loggingIn: 'Memverifikasi...',

  // Relative time
  timeNever: 'Belum pernah',
  timeJustNow: 'Baru saja',
  timeAgoSuffix: 'lalu',
  timeUnitSec: 'dtk',
  timeUnitMin: 'mnt',
  timeUnitHour: 'jam',
  timeUnitDay: 'hr',

  // Chart & telemetry shared labels
  loadingTelemetry: 'Memuat telemetri OLT...',
  chartTime: 'Waktu',
  chartTotal: 'Total',
  chartDegraded: 'terdegradasi',
  chartPeak24h: 'Puncak 24 jam',
  chartLast24h: '24 jam terakhir',
  chartRealtime: 'Throughput real-time',
  chartAggregateAll: 'Gabungan semua OLT',
  chartNoData: 'Belum ada data',
  chartCurrent: 'Saat ini',
  labelDown: 'Down',
  labelUp: 'Up',
  labelOfTotal: 'dari total',
  labelHealthy: 'Sehat',

  // Rx distribution chart
  rxMeasuredOnu: 'ONU terukur',
  rxBucketOnu: 'ONU',
  rxThresholdLine: 'Batas aman −25 dBm',

  // PON traffic breakdown
  ponTotalDown: 'Total Down',
  ponTotalUp: 'Total Up',
  ponActiveSubscribers: 'Pelanggan aktif',

  // Uplink card
  uplinkInbound: 'Inbound (Down)',
  uplinkOutbound: 'Outbound (Up)',
  uplinkUtilization: 'Utilisasi port (kapasitas {capacity})',
  uplinkChartLabel: 'Grafik throughput uplink',
  uplinkStandby: 'Standby (LACP)',
  uplinkFullDuplex: 'Full Duplex',

  // OLT detail page
  oltNotFound: 'Perangkat OLT tidak ditemukan',
  noOnuData: 'Tidak ada data ONU',
  onuConnectedUnit: 'ONU terhubung',
  ponPortsUnit: 'port PON',
  uptimeSubtitle: 'Waktu nyala perangkat',
  metricCpuSubtitle: 'Prosesor chassis',
  metricRamSubtitle: 'Memori sistem',
  metricTempSubtitle: 'Sensor board',

  editOlt: 'Ubah',
  deleteOlt: 'Hapus',
  editOltTitle: 'Ubah OLT',
  deleteOltTitle: 'Hapus OLT',
  deleteOltConfirm: 'Ketik nama OLT untuk konfirmasi',
  deleteOltWarning: 'Tindakan ini permanen. Semua PON, ONU, riwayat optik, dan alarm milik OLT ini akan ikut terhapus.',
  cancel: 'Batal',
  confirmDelete: 'Hapus permanen',
  deleting: 'Menghapus…',
  oltUpdated: 'OLT berhasil diperbarui',
  oltDeleted: 'OLT berhasil dihapus',
  sshPasswordKeepHint: 'Kosongkan untuk mempertahankan password lama',
  snmpCommunityKeepHint: 'Kosongkan untuk mempertahankan community lama',

  // Accessibility landmarks & assistive labels
  skipToContent: 'Lompat ke konten utama',
  landmarkMainNav: 'Navigasi utama',
  landmarkMainContent: 'Konten utama',
  openMenu: 'Buka menu navigasi',
  closeMenu: 'Tutup menu navigasi',
  languageSwitcher: 'Pilih bahasa',

  // Wallboard (view mode)
  navWallboard: 'Mode Layar NOC',
  wallboardTitle: 'Layar Pantau NOC',
  wallEnter: 'Mode Layar',
  wallExit: 'Keluar',
  wallFullscreen: 'Layar Penuh',
  wallFullscreenExit: 'Keluar Layar Penuh',
  wallFullscreenBlocked: 'Layar penuh diblokir browser',
  wallUpdated: 'Diperbarui',
  wallDataAsOf: 'Data per',
  wallTrafficTitle: 'Trafik Agregat',
  wallFleetTitle: 'Status OLT',
  wallAlarmTitle: 'Alarm Aktif',
  wallOpticalTitle: 'Kesehatan Optik',
  wallWorstRxLabel: 'RX TERLEMAH',
  wallAllClear: 'Semua normal — tidak ada alarm aktif',

  // Audit — Penamaan Otomatis ONU
  auditPollingTab: 'Polling',
  auditAutoNamingTab: 'Penamaan Otomatis',
  auditAutoNamingTitle: 'Audit Penamaan Otomatis',
  auditAutoNamingSubtitle: 'Riwayat ONU yang di-rename otomatis (nama lama → nama baru)',
  auditNamingShown: 'Rename tampil',
  auditNamingRenamed: 'Berhasil',
  auditNamingFailed: 'Gagal',
  auditNamingSaveFailed: 'Save gagal',
  auditNamingReconstructed: 'Rekonstruksi',
  auditNamingSource: 'Sumber',
  auditNamingAllSources: 'Semua sumber',
  auditNamingAllStatuses: 'Semua status',
  auditNamingSearch: 'Cari OLT / nama ONU',
  auditNamingSearchPlaceholder: 'Mis. GANTIWARNO atau ANDRI…',
  auditNamingOldName: 'Nama lama',
  auditNamingNewName: 'Nama baru',
  auditNamingPonOnu: 'PON / ONU',
  auditNamingSave: 'Save',
  auditNamingNoRows: 'Belum ada rename yang cocok.',
  auditNamingLoading: 'Memuat audit penamaan…',
  auditNamingLoadError: 'Gagal memuat audit penamaan',
};


const enTranslations: Translations = {
  // Common & Branding
  brandTitle: '{app}',
  brandSubtitle: 'GPON OLT Monitoring',
  langIndonesian: 'Bahasa Indonesia',
  langEnglish: 'English',
  live: 'LIVE',
  synced: 'Synced',
  disconnected: 'Disconnected',
  active: 'Active',
  online: 'Online',
  offline: 'Offline',
  warning: 'Warning',
  critical: 'Critical',
  veryCritical: 'Very Critical',
  normal: 'Normal',
  unknown: 'Unknown',

  // Nav
  navDashboard: 'Dashboard',
  navAlarms: 'Alarms',
  navOlt: 'OLT Devices',
  navSettings: 'Settings',

  // Topbar
  liveMonitoring: 'Live Monitoring',
  serverTime: 'Server Time',
  roleAdmin: 'Administrator',
  roleViewer: 'NOC Operator',
  logout: 'Logout',

  // Dashboard
  dashboardTitle: 'NOC Dashboard',
  dashboardSubtitle: 'Real-time telemetry for {company} GPON OLTs & customer ONUs',
  kpiTotalOlt: 'Total OLTs',
  kpiOltSubtitle: 'OLTs deployed in network',
  kpiPonPorts: 'Total PON Ports',
  kpiPonSubtitle: 'active PON ports',
  kpiTotalOnu: 'Total ONUs',
  kpiOnuSubtitle: 'registered subscriber ONUs',
  kpiActiveAlarms: 'Active Alarms',
  kpiAlarmSubtitle: 'unresolved',
  kpiOpticalHealth: 'Optical Health',
  kpiOpticalSubtitle: 'ONUs within safe range',
  kpiTotalTraffic: 'Total Traffic',
  kpiTrafficSubtitle: 'Combined throughput across all OLTs',
  trafficDownload: 'Download',
  trafficUpload: 'Upload',

  // Dashboard (Gemini redesign)
  toolbarPolling: 'Polling 60s',
  toolbarLastUpdated: 'Last updated',
  toolbarRefresh: 'Refresh',
  toolbarRefreshing: 'Refreshing…',
  groupAllAreas: 'All Areas',
  kpiWeakOnu: 'Weak-Signal ONUs',
  kpiWeakOnuSub: 'Rx < -25 dBm',
  kpiWeakCritical: 'Critical (< -27 dBm)',
  kpiWeakNote: 'Optical attenuation check needed',
  kpiAlarmUnacked: 'Unacknowledged',
  alarmPriorityTitle: 'Issues Right Now',
  alarmTableTitle: 'Latest Alarms',
  alarmAckMark: 'Acknowledge',
  alarmColTime: 'Time',
  alarmColOltPon: 'OLT / Port',
  alarmColDevice: 'Device / ONU',
  alarmColMessage: 'Issue',
  weakOnuThreshold: 'Threshold: -25.0 dBm',
  weakOnuColId: 'ONU ID / SN',
  trafficTrendTitle: 'Throughput & Traffic Trend (24h)',
  trafficTrendSubtitle: 'Aggregate Download & Upload traffic across all OLTs',
  trafficPerOltTitle: 'Top Traffic per OLT',
  trafficPerOltSubtitle: 'Real-time Download / Upload load',
  alarmPerOltTitle: 'Alarms per OLT',
  alarmPerOltSubtitle: 'OLTs with the most active alarms',
  alarmPerOltEmpty: 'No active alarms in this area.',
  fleetShownOfTotal: 'Showing {shown} of {total} OLTs',
  fleetColArea: 'Area / POP',
  fleetColWeakOnu: 'Weak ONUs',
  mapTitle: 'POP & OLT Schematic Map',
  mapSubtitle: 'Click a POP to filter the dashboard area',
  mapResetFilter: 'Reset POP Filter',
  mapBackboneStatus: 'Backbone Link Status',
  mapCoreBackbone: 'Core Backbone',
  mapAreas: 'POP Areas',
  onuStatusTitle: 'ONU Status',
  onuStatusSubtitle: 'ONU connection status breakdown',

  // Charts
  rxDistributionTitle: 'Rx Optical Power Distribution (dBm)',
  rxDistributionSubtitle: 'Received power level across all ONUs by range',
  opticalHealthTitle: 'ONU Optical Health',
  opticalHealthSubtitle: 'Subscriber signal quality breakdown',
  totalSubscribers: 'Total ONUs',

  // OLT Fleet Table
  oltFleetTitle: 'OLT Device Status',
  colOltName: 'OLT Name',
  colStatus: 'Status',
  colIp: 'IP Address',
  colPon: 'PON',
  colOnuTotal: 'ONU (On/Total)',
  colTraffic: 'Traffic (Down/Up)',
  colCpuRam: 'CPU / RAM',
  colTemp: 'Temp',
  colUptime: 'Uptime',
  colAction: 'Action',
  btnDetail: 'Detail',

  // OLT Inventory Page
  oltPageTitle: 'OLT Devices',
  oltPageSubtitle: 'Complete inventory of the {company} OLT fleet',
  oltSearchLabel: 'Search devices',
  oltSearchPlaceholder: 'Name, vendor, or IP address…',
  oltFilterStatus: 'Device Status',
  oltFilterVendor: 'Vendor',
  oltVendorAll: 'All Vendors',
  oltFilterGroup: 'Site Group',
  oltGroupAll: 'All Groups',
  oltGroupUngrouped: 'Ungrouped',
  oltGroupFormLabel: 'Site Group',
  oltGroupFormHint: 'Cluster by region, e.g. Klaten or Kebumen.',
  colGroup: 'Group',
  groupScopeLabel: 'Show data for',
  groupScopeAllOption: 'All Groups (Entire Fleet)',
  groupScopeBadge: 'Group',
  groupBreakdownTitle: 'Site Group Breakdown',
  groupBreakdownSubtitle: 'Select a group to focus the dashboard',
  groupCountNote: 'Group figures are the last-polled PON counters; see the KPI card for total registered ONUs.',
  groupDeviceCount: 'OLT',
  oltInventoryTitle: 'OLT Device List',
  oltShownOfTotal: 'shown of',
  oltNoMatch: 'No matching devices',
  oltNoMatchHint: 'Try a different keyword or reset the filters.',
  oltResetFilters: 'Reset filters',
  oltSortBy: 'Sort by',
  colVendor: 'Vendor',
  colAlarms: 'Alarms',

  // Live Alarm Feed
  alarmFeedTitle: 'Incoming Alarms (Live)',
  noActiveAlarms: 'No active alarms',

  // Worst ONU Card
  worstOnuTitle: 'Weakest ONU Signal (Rx)',
  worstOnuBadge: 'Needs Action',
  worstOnuSubtitle: 'ONUs with the weakest optical signal and their traffic load',
  colRank: 'No',
  colOnuName: 'ONU Name',
  colSerial: 'ONU Serial',
  colLocation: 'OLT / PON',
  colRxPower: 'Rx Power',
  colOnuTraffic: 'Traffic',

  // OLT Detail Page
  backToFleet: '← Back to OLT List',
  oltDetailTitle: 'OLT Device Detail',
  hardwareMetrics: 'Hardware Metrics & Performance',
  metricCpu: 'CPU Load',
  metricRam: 'RAM Usage',
  metricTemp: 'Board Temp',
  metricRatio: 'Online ONU Ratio',
  metricOltTraffic: 'Total OLT Traffic',
  metricTrafficPeak: 'Peak Throughput',
  uplinkTitle: 'Uplink Traffic & SFP+ Ports',
  uplinkSubtitle: 'Uplink throughput to core network',
  ponTrafficTitle: 'PON Port Traffic & Utilization',
  ponTrafficSubtitle: 'Throughput per PON port (2.5 Gbps GPON capacity)',
  ponTrafficUnavailable: 'Per-PON traffic not available on this device',
  gponCapacity: 'GPON Capacity',
  ponBreakdownTitle: 'PON Port Breakdown',
  ponClickHint: 'Click a PON row to view its connected ONU subscribers',
  colPonPort: 'PON Port',
  colPonOnline: 'Online',
  colPonOffline: 'Offline',
  colPonLowRx: 'Low Rx',
  colPonTraffic: 'Port Traffic (Down/Up)',
  colLastPoll: 'Last Polled',
  onuSubscribersTitle: 'Connected ONU Subscribers —',
  colOnuId: 'ONU ID',
  colTxPower: 'Tx Power',
  colOltRx: 'Rx at OLT',
  colDistance: 'Distance',
  colLastSeen: 'Last Seen',

  // Alarms Page
  alarmsTitle: 'Alarm & Incident Hub',
  alarmsSubtitle: 'Monitoring and response for OLT & ONU alarms',
  tabAll: 'All',
  tabActive: 'Active',
  tabCritical: 'Critical (SEV-1)',
  tabWarning: 'Warning (SEV-2)',
  tabAcknowledged: 'Acknowledged',
  tabClosed: 'Closed',
  colSeverity: 'Severity',
  colTarget: 'Device',
  colAlarmType: 'Alarm Type',
  colMessage: 'Details',
  colCreatedAt: 'Occurred At',
  btnAck: 'Ack',
  btnClose: 'Close',
  alarmAckSuccess: 'Alarm marked as acknowledged',
  alarmCloseSuccess: 'Alarm marked as closed',

  // Settings Page
  settingsTitle: 'System Settings',
  settingsSubtitle: 'Configure OLT devices, optical thresholds, and polling intervals',
  tabProvisionOlt: 'Add OLT',
  tabThresholds: 'Optical Thresholds',
  tabPolling: 'Polling Intervals',
  tabTelegram: 'Telegram Notifications',
  tabPassword: 'Change Password',
  changePasswordTitle: 'Change Password',
  changePasswordSubtitle: 'Change the password of the currently logged-in account. After success, you will be asked to log in again.',
  currentPassword: 'Current Password',
  newPassword: 'New Password',
  confirmPassword: 'Confirm New Password',
  passwordMinLength: 'Minimum 8 characters',
  passwordMismatch: 'New password and confirmation do not match',
  passwordSameAsOld: 'New password must differ from the current password',
  passwordChanged: 'Password changed. Please log in again with the new password.',
  tabUsers: 'Users',
  tabAutoNaming: 'Auto-Naming',
  autoNamingTitle: 'Automatic ONU Naming',
  autoNamingSubtitle: 'Automatic poller that names placeholder ONUs from PPPoE data. Only placeholder/empty names are touched, only online ONUs, only confident matches.',
  autoNamingEnabled: 'Enable automatic naming',
  autoNamingEnabledHint: 'When enabled, the poller will automatically rename placeholder ONUs every interval. Disable to stop it.',
  autoNamingInterval: 'Interval between cycles',
  autoNamingMaxPerOlt: 'Max renames per OLT per cycle',
  autoNamingLastRun: 'Last cycle',
  autoNamingNeverRun: 'Never ran',
  autoNamingSnapshots: 'PPPoE snapshots',
  autoNamingSnapshotFresh: 'Fresh',
  autoNamingSnapshotStale: 'Stale/missing',
  autoNamingSaveBroken: 'OLTs whose save failed (auto-naming disabled for these OLTs)',
  autoNamingWarning: 'Warning: enabling this will automatically change ONU names on the OLTs. Pilot it on one OLT first and review the results before enabling it fleet-wide.',
  tabAutoApply: 'Automation',
  autoApplyTitle: 'Scheduled Automation',
  autoApplySubtitle: 'Auto-apply switches for the two scheduled loops. Changes take effect at the next cycle — no backend restart needed.',
  autoApplyNameRecon: 'Automatic name reconciliation',
  autoApplyNameReconHint: 'When enabled, every 6 hours full names from the device web UI are copied into the database. The devices are not changed.',
  autoApplyPruning: 'Automatic pruning',
  autoApplyPruningHint: 'When enabled, every 1 hour ONU rows that no longer exist on the devices are deleted from the database (with backup).',
  autoApplyLastRun: 'Last cycle',
  autoApplyNeverRun: 'Never ran',
  autoApplyDryRun: 'Dry-run (nothing changed)',
  autoApplyApplied: 'Apply',
  autoApplyUpdated: 'names updated',
  autoApplyDeleted: 'rows deleted',
  autoApplyCandidates: 'candidates',
  userManagementTitle: 'Manage Users',
  userManagementSubtitle: 'Add or remove accounts that can log in to {app}. Only admins can manage users.',
  userListTitle: 'Current Users',
  userAddTitle: 'Add User',
  userUsername: 'Username',
  userRole: 'Role',
  userRoleAdmin: 'Administrator',
  userRoleViewer: 'Viewer (read-only)',
  userCreatedAt: 'Created',
  userDelete: 'Delete',
  userYou: '(You)',
  userDeleteConfirm: 'Are you sure you want to delete user',
  userAdded: 'User added successfully.',
  userDeleted: 'User deleted successfully.',
  userUsernameRequired: 'Username is required',
  wizTitle: 'Add OLT — Wizard',
  wizSubtitle: 'Register a new OLT in {app} in 4 steps: basics, connection test, result, save.',
  wizStepBasic: 'Basics',
  wizStepAccess: 'Access & Test',
  wizStepResult: 'Test Result',
  wizStepReview: 'Save',
  wizName: 'OLT Name',
  wizIp: 'IP Address',
  wizProtocol: 'Access Protocol',
  wizPort: 'Port',
  wizUsername: 'Username',
  wizPassword: 'Password',
  wizCommunity: 'Community String',
  wizSnmpSupplement: 'Add SNMP as a supplement',
  wizSnmpSupplementHint: 'SNMP is used for extra info (uplinks, traffic) during polling.',
  wizTestBtn: 'Test Connection',
  wizTesting: 'Testing connection...',
  wizReachable: 'Reachable',
  wizUnreachable: 'Unreachable',
  wizVendor: 'Detected Vendor',
  wizFirmware: 'Firmware',
  wizModel: 'Model',
  wizSupported: 'Supported — this OLT can be monitored.',
  wizUnsupported: 'Vendor not yet supported',
  wizUnsupportedNote: 'The vendor was detected but no collector exists for it yet. You can still register the OLT; polling will start once a collector for this vendor is added.',
  wizBack: 'Back',
  wizNext: 'Continue',
  wizSave: 'Save OLT',
  wizSaving: 'Saving...',
  wizSuccess: 'OLT registered! Polling starts automatically on the next cycle.',
  wizViewOlt: 'View OLT',
  wizInvalidIp: 'Invalid IP address',
  wizRequired: 'Required',
  wizTestFirst: 'Test the connection before saving.',
  wizVendorManual: 'Vendor (auto-detected, editable)',
  telegramTitle: 'NOC Telegram Bot Integration',
  telegramSubtitle: 'Send automatic alerts to a Telegram group or channel when incidents occur',
  telegramBotToken: 'Bot API Token',
  telegramChatId: 'Chat ID / Group ID',
  telegramThreadId: 'Message Thread ID (optional, for forum topics)',
  telegramTriggers: 'Notification Triggers',
  telegramOnCritical: 'Send on SEV-1 critical alarms (LOS / extreme attenuation)',
  telegramOnWarning: 'Send on SEV-2 warning alarms (attenuation nearing threshold)',
  telegramOnRecovery: 'Send a notification when a device returns to normal',
  telegramOnOltOffline: 'Send immediately when an OLT becomes unreachable',
  telegramTestBtn: 'Send Test Notification',
  telegramTesting: 'Sending...',
  telegramPreviewTitle: 'Telegram Message Format Preview',
  telegramSentBadge: 'Sent to Telegram',
  telegramResendBtn: 'Resend to Telegram',
  adminNotice: 'Only Administrator accounts can change these settings.',
  saveSettings: 'Save Configuration',
  saving: 'Saving...',
  savedSuccess: 'Settings saved successfully.',

  // Login Page
  loginTitle: 'Sign in to {app}',
  loginSubtitle: '{company} FTTH Access Network Monitoring Panel',
  labelUsername: 'Username',
  labelPassword: 'Password',
  btnLogin: 'Sign In',
  loggingIn: 'Authenticating...',

  // Relative time
  timeNever: 'Never',
  timeJustNow: 'Just now',
  timeAgoSuffix: 'ago',
  timeUnitSec: 's',
  timeUnitMin: 'm',
  timeUnitHour: 'h',
  timeUnitDay: 'd',

  // Chart & telemetry shared labels
  loadingTelemetry: 'Loading OLT telemetry...',
  chartTime: 'Time',
  chartTotal: 'Total',
  chartDegraded: 'degraded',
  chartPeak24h: '24h peak',
  chartLast24h: 'Last 24 hours',
  chartRealtime: 'Real-time throughput',
  chartAggregateAll: 'All OLTs combined',
  chartNoData: 'No data yet',
  chartCurrent: 'Current',
  labelDown: 'Down',
  labelUp: 'Up',
  labelOfTotal: 'of total',
  labelHealthy: 'Healthy',

  // Rx distribution chart
  rxMeasuredOnu: 'ONUs measured',
  rxBucketOnu: 'ONUs',
  rxThresholdLine: 'Safe limit −25 dBm',

  // PON traffic breakdown
  ponTotalDown: 'Total Down',
  ponTotalUp: 'Total Up',
  ponActiveSubscribers: 'Active subscribers',

  // Uplink card
  uplinkInbound: 'Inbound (Down)',
  uplinkOutbound: 'Outbound (Up)',
  uplinkUtilization: 'Port utilization ({capacity} capacity)',
  uplinkChartLabel: 'Uplink throughput graph',
  uplinkStandby: 'Standby (LACP)',
  uplinkFullDuplex: 'Full Duplex',

  // OLT detail page
  oltNotFound: 'OLT device not found',
  noOnuData: 'No ONU data',
  onuConnectedUnit: 'ONUs connected',
  ponPortsUnit: 'PON ports',
  uptimeSubtitle: 'Device uptime',
  metricCpuSubtitle: 'Chassis core',
  metricRamSubtitle: 'System RAM',
  metricTempSubtitle: 'Board sensor',

  editOlt: 'Edit',
  deleteOlt: 'Delete',
  editOltTitle: 'Edit OLT',
  deleteOltTitle: 'Delete OLT',
  deleteOltConfirm: 'Type the OLT name to confirm',
  deleteOltWarning: 'This action is permanent. All PONs, ONUs, optical history, and alarms belonging to this OLT will be deleted too.',
  cancel: 'Cancel',
  confirmDelete: 'Delete permanently',
  deleting: 'Deleting…',
  oltUpdated: 'OLT updated successfully',
  oltDeleted: 'OLT deleted successfully',
  sshPasswordKeepHint: 'Leave blank to keep current password',
  snmpCommunityKeepHint: 'Leave blank to keep current community',

  // Accessibility landmarks & assistive labels
  skipToContent: 'Skip to main content',
  landmarkMainNav: 'Main navigation',
  landmarkMainContent: 'Main content',
  openMenu: 'Open navigation menu',
  closeMenu: 'Close navigation menu',
  languageSwitcher: 'Select language',

  // Wallboard (view mode)
  navWallboard: 'NOC Wallboard',
  wallboardTitle: 'NOC Wallboard',
  wallEnter: 'Wallboard',
  wallExit: 'Exit',
  wallFullscreen: 'Fullscreen',
  wallFullscreenExit: 'Exit Fullscreen',
  wallFullscreenBlocked: 'Fullscreen blocked by browser',
  wallUpdated: 'Updated',
  wallDataAsOf: 'Data as of',
  wallTrafficTitle: 'Aggregate Traffic',
  wallFleetTitle: 'OLT Status',
  wallAlarmTitle: 'Active Alarms',
  wallOpticalTitle: 'Optical Health',
  wallWorstRxLabel: 'WEAKEST RX',
  wallAllClear: 'All clear — no active alarms',

  // Audit — ONU Auto-Naming
  auditPollingTab: 'Polling',
  auditAutoNamingTab: 'Auto-Naming',
  auditAutoNamingTitle: 'Auto-Naming Audit',
  auditAutoNamingSubtitle: 'History of automatically renamed ONUs (old name → new name)',
  auditNamingShown: 'Renames shown',
  auditNamingRenamed: 'Renamed',
  auditNamingFailed: 'Failed',
  auditNamingSaveFailed: 'Save failed',
  auditNamingReconstructed: 'Reconstructed',
  auditNamingSource: 'Source',
  auditNamingAllSources: 'All sources',
  auditNamingAllStatuses: 'All statuses',
  auditNamingSearch: 'Search OLT / ONU name',
  auditNamingSearchPlaceholder: 'E.g. GANTIWARNO or ANDRI…',
  auditNamingOldName: 'Old name',
  auditNamingNewName: 'New name',
  auditNamingPonOnu: 'PON / ONU',
  auditNamingSave: 'Save',
  auditNamingNoRows: 'No matching renames yet.',
  auditNamingLoading: 'Loading naming audit…',
  auditNamingLoadError: 'Failed to load naming audit',
};


export const translationsRecord: Record<Language, Translations> = {
  id: idTranslations,
  en: enTranslations,
};

interface LanguageStore {
  language: Language;
  setLanguage: (lang: Language) => void;
  toggleLanguage: () => void;
}

export const useLanguageStore = create<LanguageStore>((set) => ({
  language: 'id', // Default primary is Bahasa Indonesia
  setLanguage: (lang) => {
    if (typeof window !== 'undefined') {
      try {
        localStorage.setItem('jogomon_lang', lang);
      } catch { }
    }
    set({ language: lang });
  },
  toggleLanguage: () => {
    set((state) => {
      const next = state.language === 'id' ? 'en' : 'id';
      if (typeof window !== 'undefined') {
        try {
          localStorage.setItem('jogomon_lang', next);
        } catch { }
      }
      return { language: next };
    });
  },
}));

export function useTranslation() {
  const { language, setLanguage, toggleLanguage } = useLanguageStore();
  // White-label: merek aktif dari /api/branding (fallback JOGO-MON).
  // useBranding() memicu fetch sekali dan menjaga document.title.
  const brand = useBranding();
  const base = translationsRecord[language] || idTranslations;
  // String yang mengandung {app}/{company} diganti dengan merek aktif.
  // Memo supaya objek `t` stabil antar render.
  const t = useMemo(() => {
    const out = {} as Translations;
    (Object.keys(base) as (keyof Translations)[]).forEach((key) => {
      const value = base[key];
      out[key] = typeof value === 'string' ? applyBranding(value, brand) : value;
    });
    return out;
  }, [base, brand]);
  return { t, language, setLanguage, toggleLanguage };
}

/**
 * Non-hook accessor untuk dipakai di util biasa (mis. formatter di lib/utils.ts).
 * Tetap sinkron dengan store karena komponen pemanggil umumnya sudah re-render
 * lewat useTranslation saat bahasa berubah. Merek diambil dari store branding
 * (nilai default JOGO-MON kalau fetch belum selesai).
 */
export function getTranslations(): Translations {
  const base = translationsRecord[useLanguageStore.getState().language] || idTranslations;
  const s = useBrandingStore.getState();
  const brand: Branding = {
    appName: s.appName,
    companyName: s.companyName,
    tagline: s.tagline,
    logoUrl: s.logoUrl,
  };
  const out = {} as Translations;
  (Object.keys(base) as (keyof Translations)[]).forEach((key) => {
    const value = base[key];
    out[key] = typeof value === 'string' ? applyBranding(value, brand) : value;
  });
  return out;
}
