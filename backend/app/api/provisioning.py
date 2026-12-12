"""Provisioning ONU — Authorization Presets (Fase 2B #6, HSGQ EPON).

MVP = manual apply dengan preview + persetujuan eksplisit. Semua endpoint
admin-only. Tidak ada auto-apply / cron / loop.

- Preset CRUD: `GET/POST /presets`, `GET/PUT/DELETE /presets/{id}`.
- `GET /presets/{id}/match?olt_id=...` — ONU yang cocok (read-only, dari DB).
- `POST /presets/{id}/preview` — dry-run: perintah CLI yang AKAN dijalankan
  per ONU (TIDAK ada tulis, TIDAK ada baris audit).
- `POST /presets/{id}/apply` — eksekusi (maks 5 ONU, audit penuh).
- `POST /onu/{onu_id}/reboot` — reboot satu ONU (A1).
- `POST /onu/{onu_id}/rename` — rename satu ONU manual (A2, nama diketik NOC).
- `POST /onu/{onu_id}/delete` — hapus (deregister) satu ONU (A4).
- `GET /audit` — riwayat provisioning.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OLT, ONU, PON, OnuProvisioningAudit, OnuProvisioningPreset
from app.schemas import (
    ApplyOut,
    DeleteIn,
    DeleteOut,
    MatchedOnuOut,
    PresetCreate,
    PresetOut,
    PresetUpdate,
    PreviewOnuOut,
    PreviewOut,
    ProvisioningAuditOut,
    RebootOut,
    RenameIn,
    RenameOut,
)
from app.services.auth import AdminUser
from app.services.tenant_scope import scope as tenant_scope
from app.services.tenant_scope import scoped_get, stamp
from app.services.provisioning import (
    MAX_BATCH,
    ProvisioningError,
    apply_preset_blocking,
    delete_onu_blocking,
    is_sraten,
    onu_matches_conditions,
    preview_preset_blocking,
    reboot_onu_blocking,
    rename_onu_manual_blocking,
    resolve_naming_pattern,
    resolve_pppoe_map,
    run_blocking,
    validate_manual_description,
    validate_manual_name,
    validate_preset,
)

router = APIRouter(prefix="/provisioning", tags=["provisioning"])
DB = Annotated[AsyncSession, Depends(get_db)]


def _preset_out(preset: OnuProvisioningPreset, olt_name: str | None) -> PresetOut:
    return PresetOut(
        id=preset.id,
        name=preset.name,
        description=preset.description,
        olt_id=preset.olt_id,
        olt_name=olt_name,
        conditions=dict(preset.conditions or {}),
        template=dict(preset.template or {}),
        is_default=preset.is_default,
        created_by=preset.created_by,
        created_at=preset.created_at,
        updated_at=preset.updated_at,
    )


async def _get_preset(db: AsyncSession, preset_id: uuid.UUID) -> OnuProvisioningPreset:
    preset = await scoped_get(db, OnuProvisioningPreset, preset_id)
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preset tidak ditemukan")
    return preset


async def _get_olt(db: AsyncSession, olt_id: uuid.UUID) -> OLT:
    olt = await scoped_get(db, OLT, olt_id)
    if olt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OLT tidak ditemukan")
    return olt


def _require_hsgq_epon(olt: OLT) -> None:
    """Tolak OLT yang bukan HSGQ EPON (MVP hanya HSGQ EPON).

    Vendor saja tidak cukup: TegalYoso (G02ID/GPON) tercatat vendor
    HSGQ-E04MID di DB — pembedanya adalah firmware. Firmware kosong =
    belum pernah polling sukses -> fail-closed (tidak bisa memastikan
    dialeknya).
    """
    if not (olt.vendor or "").startswith("HSGQ"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Provisioning MVP hanya untuk HSGQ EPON (OLT ini vendor {olt.vendor}).",
        )
    fw = (olt.firmware or "").upper()
    if not fw:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Firmware OLT belum diketahui (belum pernah polling sukses) — "
            "provisioning ditolak.",
        )
    if "G02ID" in fw:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "OLT ini GPON (G02ID) — belum didukung di MVP (hanya HSGQ EPON).",
        )
    if "JL04" in fw or "V160" in fw:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "OLT ini VSOL/JL04-L3 — belum didukung di MVP (hanya HSGQ EPON).",
        )


def _reject_sraten(olt: OLT) -> None:
    """Gate 4 — Sraten dikecualikan selamanya (save rusak, reboot = hapus nama)."""
    if is_sraten(olt):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Sraten dikecualikan dari provisioning selamanya (save-nya rusak, "
            "code 1013; reboot akan menghapus 128 nama).",
        )


async def _clear_other_defaults(
    db: AsyncSession, olt_id: uuid.UUID | None, exclude_id: uuid.UUID | None
) -> None:
    """Satu preset default per OLT (atau satu default global)."""
    stmt = tenant_scope(select(OnuProvisioningPreset).where(
        OnuProvisioningPreset.is_default.is_(True)
    ), OnuProvisioningPreset)
    if olt_id is None:
        stmt = stmt.where(OnuProvisioningPreset.olt_id.is_(None))
    else:
        stmt = stmt.where(OnuProvisioningPreset.olt_id == olt_id)
    if exclude_id is not None:
        stmt = stmt.where(OnuProvisioningPreset.id != exclude_id)
    for other in (await db.execute(stmt)).scalars().all():
        other.is_default = False


async def _olt_names(db: AsyncSession, olt_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not olt_ids:
        return {}
    rows = (
        await db.execute(tenant_scope(select(OLT.id, OLT.name).where(OLT.id.in_(olt_ids)), OLT))
    ).all()
    return {i: n for i, n in rows}


async def _match_targets(
    db: AsyncSession, preset: OnuProvisioningPreset, olt: OLT
) -> list[dict]:
    """ONU di OLT yang cocok dengan conditions preset (dari DB).

    Mengembalikan list dict {onu_id, pon_label, pon_port, onu_index,
    serial_number, name, status}. Hanya ONU yang cocok — belum difilter
    online (online dicek di preview/apply, live).
    """
    rows = (
        await db.execute(
            tenant_scope(select(ONU, PON.port, PON.slot)
            .join(PON, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt.id)
            .order_by(PON.port, ONU.onu_id), ONU, PON)
        )
    ).all()
    conditions = preset.conditions or {}
    targets: list[dict] = []
    for onu, pon_port, pon_slot in rows:
        if not onu_matches_conditions(
            pon_port=pon_port,
            serial_number=onu.serial_number,
            name=onu.name,
            conditions=conditions,
        ):
            continue
        targets.append(
            {
                "onu_id": onu.id,
                "pon_label": f"{pon_slot}/{pon_port}",
                "pon_port": pon_port,
                "onu_index": onu.onu_id,
                "serial_number": onu.serial_number,
                "name": onu.name,
                "status": onu.status.value if hasattr(onu.status, "value") else str(onu.status),
            }
        )
    return targets


async def _resolve_match_olt(
    db: AsyncSession, preset: OnuProvisioningPreset, olt_id: uuid.UUID | None
) -> OLT:
    """Tentukan OLT untuk match/preview/apply dari preset + param.

    Preset terikat OLT -> pakai OLT itu (param yang berbeda ditolak).
    Preset global (olt_id NULL) -> olt_id wajib diisi.
    """
    if preset.olt_id is not None:
        if olt_id is not None and olt_id != preset.olt_id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Preset ini terikat ke satu OLT — olt_id tidak boleh berbeda.",
            )
        olt = await _get_olt(db, preset.olt_id)
    else:
        if olt_id is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Preset ini global — pilih OLT dulu (olt_id).",
            )
        olt = await _get_olt(db, olt_id)
    _reject_sraten(olt)
    _require_hsgq_epon(olt)
    return olt


async def _insert_audit_rows(db: AsyncSession, rows: list[dict]) -> None:
    for r in rows:
        db.add(stamp(
            OnuProvisioningAudit(
                preset_id=r.get("preset_id"),
                olt_id=r.get("olt_id"),
                onu_id=_to_uuid(r.get("onu_id")),
                pon_label=r.get("pon_label"),
                onu_index=r.get("onu_index"),
                onu_name=r.get("onu_name"),
                action=r.get("action", "apply_preset"),
                detail=r.get("detail") or {},
                result=r.get("result", "failed"),
                error=r.get("error"),
                performed_by=r.get("performed_by"),
            )
        ))
    await db.flush()


def _to_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


# --------------------------------------------------------------------------
# Preset CRUD
# --------------------------------------------------------------------------


@router.get("/presets", response_model=list[PresetOut])
async def list_presets(
    db: DB,
    _: AdminUser,
    olt_id: uuid.UUID | None = Query(default=None),
) -> list[PresetOut]:
    stmt = tenant_scope(select(OnuProvisioningPreset).order_by(
        OnuProvisioningPreset.created_at.desc()
    ), OnuProvisioningPreset)
    if olt_id is not None:
        stmt = stmt.where(
            (OnuProvisioningPreset.olt_id == olt_id)
            | (OnuProvisioningPreset.olt_id.is_(None))
        )
    presets = (await db.execute(stmt)).scalars().all()
    names = await _olt_names(
        db, {p.olt_id for p in presets if p.olt_id is not None}
    )
    return [_preset_out(p, names.get(p.olt_id) if p.olt_id else None) for p in presets]


@router.post("/presets", response_model=PresetOut, status_code=status.HTTP_201_CREATED)
async def create_preset(
    db: DB,
    user: AdminUser,
    body: PresetCreate,
) -> PresetOut:
    try:
        from app.services.provisioning import validate_conditions, validate_template

        validate_conditions(body.conditions.model_dump())
        validate_template(body.template.model_dump())
    except ProvisioningError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if body.olt_id is not None:
        olt = await _get_olt(db, body.olt_id)
        _reject_sraten(olt)
    preset = stamp(OnuProvisioningPreset(
        name=body.name.strip(),
        description=(body.description or "").strip() or None,
        olt_id=body.olt_id,
        conditions=body.conditions.model_dump(),
        template=body.template.model_dump(),
        is_default=body.is_default,
        created_by=user.username,
    ))
    if body.is_default:
        await _clear_other_defaults(db, body.olt_id, None)
    db.add(preset)
    try:
        await db.flush()
    except Exception as exc:  # noqa: BLE001 — nama duplikat dll.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Preset gagal dibuat: {exc}",
        ) from exc
    await db.commit()
    await db.refresh(preset)
    names = await _olt_names(
        db, {preset.olt_id} if preset.olt_id is not None else set()
    )
    return _preset_out(
        preset, names.get(preset.olt_id) if preset.olt_id else None
    )


@router.get("/presets/{preset_id}", response_model=PresetOut)
async def get_preset(db: DB, _: AdminUser, preset_id: uuid.UUID) -> PresetOut:
    preset = await _get_preset(db, preset_id)
    names = await _olt_names(
        db, {preset.olt_id} if preset.olt_id is not None else set()
    )
    return _preset_out(
        preset, names.get(preset.olt_id) if preset.olt_id else None
    )


@router.put("/presets/{preset_id}", response_model=PresetOut)
async def update_preset(
    db: DB,
    user: AdminUser,
    preset_id: uuid.UUID,
    body: PresetUpdate,
) -> PresetOut:
    preset = await _get_preset(db, preset_id)
    if body.conditions is not None:
        try:
            from app.services.provisioning import validate_conditions

            validate_conditions(body.conditions.model_dump())
        except ProvisioningError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
        preset.conditions = body.conditions.model_dump()
    if body.template is not None:
        try:
            from app.services.provisioning import validate_template

            validate_template(body.template.model_dump())
        except ProvisioningError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
        preset.template = body.template.model_dump()
    if body.name is not None:
        preset.name = body.name.strip()
    if body.description is not None:
        preset.description = body.description.strip() or None
    if body.olt_id is not None:
        olt = await _get_olt(db, body.olt_id)
        _reject_sraten(olt)
        preset.olt_id = body.olt_id
    if body.is_default is not None:
        preset.is_default = body.is_default
        if body.is_default:
            await _clear_other_defaults(db, preset.olt_id, preset.id)
    try:
        await db.flush()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Preset gagal diubah: {exc}",
        ) from exc
    await db.commit()
    await db.refresh(preset)
    names = await _olt_names(
        db, {preset.olt_id} if preset.olt_id is not None else set()
    )
    return _preset_out(
        preset, names.get(preset.olt_id) if preset.olt_id else None
    )


@router.delete("/presets/{preset_id}")
async def delete_preset(
    db: DB, _: AdminUser, preset_id: uuid.UUID
) -> dict[str, str]:
    preset = await _get_preset(db, preset_id)
    await db.execute(
        tenant_scope(delete(OnuProvisioningPreset).where(
            OnuProvisioningPreset.id == preset.id
        ), OnuProvisioningPreset)
    )
    await db.commit()
    return {"message": f"Preset {preset.name} dihapus"}


# --------------------------------------------------------------------------
# Match (read-only)
# --------------------------------------------------------------------------


@router.get("/presets/{preset_id}/match", response_model=list[MatchedOnuOut])
async def match_preset(
    db: DB,
    _: AdminUser,
    preset_id: uuid.UUID,
    olt_id: uuid.UUID | None = Query(default=None),
) -> list[MatchedOnuOut]:
    preset = await _get_preset(db, preset_id)
    try:
        validate_preset(preset)
    except ProvisioningError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    olt = await _resolve_match_olt(db, preset, olt_id)
    targets = await _match_targets(db, preset, olt)
    # Resolusi {pppoe} (read-only, best-effort) untuk nama hasil template.
    pppoe_map: dict = {}
    naming_pattern = (preset.template or {}).get("naming_pattern")
    if naming_pattern and "{pppoe}" in naming_pattern:
        try:
            pppoe_map = await run_blocking(resolve_pppoe_map, olt)
        except Exception:  # noqa: BLE001 — gagal baca PPPoE = peta kosong
            pppoe_map = {}
    out: list[MatchedOnuOut] = []
    for t in targets:
        resolved = resolve_naming_pattern(
            naming_pattern,
            pppoe=pppoe_map.get((t["pon_port"], t["onu_index"])),
            olt_name=olt.name,
            pon=t["pon_port"],
            onu=t["onu_index"],
            sn=t.get("serial_number"),
        )
        note = None
        if naming_pattern and resolved is None:
            note = "Penamaan dilewati — username PPPoE tidak ditemukan."
        elif naming_pattern and resolved == t.get("name"):
            note = "Nama sudah sesuai template."
        out.append(
            MatchedOnuOut(
                onu_id=t["onu_id"],
                pon_label=t["pon_label"],
                onu_index=t["onu_index"],
                serial_number=t.get("serial_number"),
                name=t.get("name"),
                status=t["status"],
                resolved_name=resolved,
                note=note,
            )
        )
    return out


# --------------------------------------------------------------------------
# Preview (dry-run) + Apply
# --------------------------------------------------------------------------


@router.post("/presets/{preset_id}/preview", response_model=PreviewOut)
async def preview_apply(
    db: DB,
    _: AdminUser,
    preset_id: uuid.UUID,
    body: dict,
) -> PreviewOut:
    preset = await _get_preset(db, preset_id)
    try:
        validate_preset(preset)
    except ProvisioningError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    onu_ids = _parse_onu_ids(body)
    if len(onu_ids) > MAX_BATCH:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Maksimal {MAX_BATCH} ONU per batch (dapat {len(onu_ids)}). "
            "Pecah jadi beberapa batch.",
        )
    olt = await _resolve_apply_olt(db, preset, onu_ids)
    targets = await _load_targets(db, olt, onu_ids)
    matched = await _match_targets(db, preset, olt)
    matched_ids = {t["onu_id"] for t in matched}
    # ONU di luar match set preset = skip (gate 2), dicatat di hasil.
    online_targets: list[dict] = []
    onus: list[PreviewOnuOut] = []
    for t in targets:
        if t["onu_id"] not in matched_ids:
            onus.append(
                PreviewOnuOut(
                    onu_id=t["onu_id"],
                    pon_label=t["pon_label"],
                    onu_index=t["onu_index"],
                    onu_name=t.get("name"),
                    commands=[],
                    before={},
                    after={},
                    skipped=True,
                    skip_reason="Tidak cocok dengan conditions preset.",
                )
            )
        elif t["status"] != "online":
            onus.append(
                PreviewOnuOut(
                    onu_id=t["onu_id"],
                    pon_label=t["pon_label"],
                    onu_index=t["onu_index"],
                    onu_name=t.get("name"),
                    commands=[],
                    before={},
                    after={},
                    skipped=True,
                    skip_reason=f"ONU offline di database (status: {t['status']}).",
                )
            )
        else:
            online_targets.append(t)
    if online_targets:
        try:
            result = await run_blocking(
                preview_preset_blocking,
                olt=olt, preset=preset, targets=online_targets,
            )
        except ProvisioningError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"Preview gagal: {exc}"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"Preview gagal: {exc}"
            ) from exc
        for item in result["onus"]:
            onus.append(PreviewOnuOut(**item))
        warnings = result.get("warnings", [])
    else:
        warnings = []
    # Urutkan hasil mengikuti urutan onu_ids yang diminta.
    order = {u: i for i, u in enumerate(onu_ids)}
    onus.sort(key=lambda o: order.get(o.onu_id, 999))
    return PreviewOut(
        preset_id=preset.id,
        preset_name=preset.name,
        olt_id=olt.id,
        olt_name=olt.name,
        onus=onus,
        warnings=warnings,
    )


@router.post("/presets/{preset_id}/apply", response_model=ApplyOut)
async def apply_preset(
    db: DB,
    user: AdminUser,
    preset_id: uuid.UUID,
    body: dict,
) -> ApplyOut:
    preset = await _get_preset(db, preset_id)
    try:
        validate_preset(preset)
    except ProvisioningError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    onu_ids = _parse_onu_ids(body)
    if len(onu_ids) > MAX_BATCH:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Maksimal {MAX_BATCH} ONU per batch (dapat {len(onu_ids)}). "
            "Pecah jadi beberapa batch.",
        )
    olt = await _resolve_apply_olt(db, preset, onu_ids)
    targets = await _load_targets(db, olt, onu_ids)
    matched = await _match_targets(db, preset, olt)
    matched_ids = {t["onu_id"] for t in matched}
    online_targets: list[dict] = []
    results: list[dict] = []
    audit_rows: list[dict] = []
    for t in targets:
        base = {
            "onu_id": str(t["onu_id"]),
            "pon_label": t["pon_label"],
            "onu_index": t["onu_index"],
            "onu_name": t.get("name"),
        }
        if t["onu_id"] not in matched_ids:
            results.append(
                {**base, "result": "skipped", "commands": [],
                 "error": "Tidak cocok dengan conditions preset."}
            )
            audit_rows.append(
                {**base, "preset_id": preset.id, "olt_id": olt.id,
                 "action": "apply_preset", "detail": {},
                 "result": "skipped",
                 "error": "Tidak cocok dengan conditions preset.",
                 "performed_by": user.username}
            )
        elif t["status"] != "online":
            results.append(
                {**base, "result": "skipped", "commands": [],
                 "error": f"ONU offline di database (status: {t['status']})."}
            )
            audit_rows.append(
                {**base, "preset_id": preset.id, "olt_id": olt.id,
                 "action": "apply_preset", "detail": {},
                 "result": "skipped",
                 "error": f"ONU offline di database (status: {t['status']}).",
                 "performed_by": user.username}
            )
        else:
            online_targets.append(t)
    if online_targets:
        try:
            exec_result = await run_blocking(
                apply_preset_blocking,
                olt=olt, preset=preset, targets=online_targets,
                performed_by=user.username, audit_rows=audit_rows,
            )
        except ProvisioningError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"Apply gagal: {exc}"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"Apply gagal: {exc}"
            ) from exc
        results.extend(exec_result["results"])
    # Tulis semua baris audit (executor + pre-skip) dalam satu transaksi.
    await _insert_audit_rows(db, audit_rows)
    await db.commit()
    # Urutkan hasil mengikuti urutan onu_ids yang diminta.
    order = {u: i for i, u in enumerate(onu_ids)}
    results.sort(key=lambda r: order.get(uuid.UUID(r["onu_id"]), 999))
    applied = sum(1 for r in results if r["result"] == "applied")
    failed = sum(1 for r in results if r["result"] in ("failed", "failed-verify"))
    skipped = sum(1 for r in results if r["result"] == "skipped")
    return ApplyOut(
        preset_id=preset.id,
        preset_name=preset.name,
        olt_id=olt.id,
        olt_name=olt.name,
        applied=applied,
        failed=failed,
        skipped=skipped,
        results=results,
    )


def _parse_onu_ids(body: dict) -> list[uuid.UUID]:
    """Parse body {onu_ids: [...]} -> list UUID (1..MAX_BATCH divalidasi pemanggil)."""
    if not isinstance(body, dict):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Body harus berupa {onu_ids: [...]}."
        )
    raw = body.get("onu_ids")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "onu_ids harus berupa daftar berisi minimal 1 ONU.",
        )
    try:
        ids = [uuid.UUID(str(x)) for x in raw]
    except (ValueError, AttributeError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "onu_ids berisi nilai yang bukan UUID.",
        ) from exc
    if len(set(ids)) != len(ids):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "onu_ids tidak boleh berisi duplikat.",
        )
    return ids


async def _resolve_apply_olt(
    db: AsyncSession, preset: OnuProvisioningPreset, onu_ids: list[uuid.UUID]
) -> OLT:
    """Tentukan OLT target apply: dari preset (jika terikat) atau dari ONU.

    Semua onu_ids harus berada di OLT yang sama; preset terikat OLT harus
    cocok dengan OLT itu.
    """
    rows = (
        await db.execute(
            tenant_scope(select(ONU.id, PON.olt_id)
            .join(PON, ONU.pon_id == PON.id)
            .where(ONU.id.in_(onu_ids)), ONU, PON)
        )
    ).all()
    found = {onu_id: olt_id for onu_id, olt_id in rows}
    missing = [u for u in onu_ids if u not in found]
    if missing:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"ONU tidak ditemukan: {', '.join(str(m) for m in missing)}.",
        )
    olt_ids = set(found.values())
    if len(olt_ids) != 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Semua ONU dalam satu batch harus berada di OLT yang sama.",
        )
    olt_id = next(iter(olt_ids))
    if preset.olt_id is not None and preset.olt_id != olt_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Preset ini terikat ke OLT lain — ONU harus dari OLT preset.",
        )
    olt = await _get_olt(db, olt_id)
    _reject_sraten(olt)
    _require_hsgq_epon(olt)
    return olt


async def _load_targets(
    db: AsyncSession, olt: OLT, onu_ids: list[uuid.UUID]
) -> list[dict]:
    """Muat baris target ONU (urut sesuai onu_ids) untuk preview/apply."""
    rows = (
        await db.execute(
            tenant_scope(select(ONU, PON.port, PON.slot)
            .join(PON, ONU.pon_id == PON.id)
            .where(ONU.id.in_(onu_ids), PON.olt_id == olt.id), ONU, PON)
        )
    ).all()
    by_id = {
        onu.id: {
            "onu_id": onu.id,
            "pon_label": f"{slot}/{port}",
            "pon_port": port,
            "onu_index": onu.onu_id,
            "serial_number": onu.serial_number,
            "name": onu.name,
            "status": onu.status.value if hasattr(onu.status, "value") else str(onu.status),
        }
        for onu, port, slot in rows
    }
    return [by_id[u] for u in onu_ids if u in by_id]


# --------------------------------------------------------------------------
# Reboot satu ONU
# --------------------------------------------------------------------------


@router.post("/onu/{onu_id}/reboot", response_model=RebootOut)
async def reboot_onu(
    db: DB,
    user: AdminUser,
    onu_id: uuid.UUID,
) -> RebootOut:
    row = (
        await db.execute(
            tenant_scope(select(ONU, PON.port, PON.slot, OLT)
            .join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id)
            .where(ONU.id == onu_id), ONU, PON, OLT)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU tidak ditemukan")
    onu, pon_port, pon_slot, olt = row
    _reject_sraten(olt)
    _require_hsgq_epon(olt)
    target = {
        "onu_id": onu.id,
        "pon_label": f"{pon_slot}/{pon_port}",
        "pon_port": pon_port,
        "onu_index": onu.onu_id,
        "serial_number": onu.serial_number,
        "name": onu.name,
        "status": onu.status.value if hasattr(onu.status, "value") else str(onu.status),
    }
    if target["status"] != "online":
        result = {
            "result": "skipped",
            "error": f"ONU offline di database (status: {target['status']}).",
        }
    else:
        try:
            result = await run_blocking(
                reboot_onu_blocking,
                olt=olt, target=target, performed_by=user.username,
            )
        except ProvisioningError as exc:
            result = {"result": "failed", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            result = {"result": "failed", "error": str(exc)}
    await _insert_audit_rows(
        db,
        [
            {
                "preset_id": None,
                "olt_id": olt.id,
                "onu_id": str(onu.id),
                "pon_label": target["pon_label"],
                "onu_index": onu.onu_id,
                "onu_name": onu.name,
                "action": "reboot",
                # A1: detail berisi output mentah perintah reboot + timestamp
                # + catatan jujur (bukan {} kosong).
                "detail": result.get("detail") or {},
                "result": result["result"],
                "error": result.get("error"),
                "performed_by": user.username,
            }
        ],
    )
    await db.commit()
    _detail = result.get("detail") or {}
    return RebootOut(
        onu_id=onu.id,
        pon_label=target["pon_label"],
        onu_index=onu.onu_id,
        onu_name=onu.name,
        result=result["result"],
        error=result.get("error"),
        # A1: catatan jujur — "applied" = perintah terkirim, bukan
        # konfirmasi reboot berhasil (verifikasi di polling berikutnya).
        note=_detail.get("note") if isinstance(_detail, dict) else None,
    )


# --------------------------------------------------------------------------
# Rename satu ONU (manual — A2)
# --------------------------------------------------------------------------


@router.post("/onu/{onu_id}/rename", response_model=RenameOut)
async def rename_onu(
    db: DB,
    user: AdminUser,
    onu_id: uuid.UUID,
    body: RenameIn,
) -> RenameOut:
    """Rename satu ONU dengan nama yang diketik NOC (bukan dari PPPoE).

    Reuse jalur rename web auto-naming (sudah terbukti + verify-after).
    Online-only (DB + live). Sraten ditolak. Bukan bagian preset.
    """
    row = (
        await db.execute(
            tenant_scope(select(ONU, PON.port, PON.slot, OLT)
            .join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id)
            .where(ONU.id == onu_id), ONU, PON, OLT)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU tidak ditemukan")
    onu, pon_port, pon_slot, olt = row
    _reject_sraten(olt)
    _require_hsgq_epon(olt)
    try:
        new_name = validate_manual_name(body.name)
        new_desc = validate_manual_description(body.description)
    except ProvisioningError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    target = {
        "onu_id": onu.id,
        "pon_label": f"{pon_slot}/{pon_port}",
        "pon_port": pon_port,
        "onu_index": onu.onu_id,
        "serial_number": onu.serial_number,
        "name": onu.name,
        "status": onu.status.value if hasattr(onu.status, "value") else str(onu.status),
    }
    if target["status"] != "online":
        result = {
            "result": "skipped",
            "error": f"ONU offline di database (status: {target['status']}).",
            "detail": {},
        }
    else:
        try:
            result = await run_blocking(
                rename_onu_manual_blocking,
                olt=olt, target=target, new_name=new_name,
                new_desc=new_desc, performed_by=user.username,
            )
        except ProvisioningError as exc:
            result = {"result": "failed", "error": str(exc), "detail": {}}
        except Exception as exc:  # noqa: BLE001
            result = {"result": "failed", "error": str(exc), "detail": {}}
    _detail = result.get("detail") or {}
    await _insert_audit_rows(
        db,
        [
            {
                "preset_id": None,
                "olt_id": olt.id,
                "onu_id": str(onu.id),
                "pon_label": target["pon_label"],
                "onu_index": onu.onu_id,
                "onu_name": onu.name,
                "action": "rename",
                "detail": _detail,
                "result": result["result"],
                "error": result.get("error"),
                "performed_by": user.username,
            }
        ],
    )
    await db.commit()
    return RenameOut(
        onu_id=onu.id,
        pon_label=target["pon_label"],
        onu_index=onu.onu_id,
        onu_name=onu.name,
        onu_name_old=_detail.get("old_name") if isinstance(_detail, dict) else onu.name,
        onu_name_new=new_name,
        result=result["result"],
        error=result.get("error"),
    )


# --------------------------------------------------------------------------
# Hapus satu ONU (deregister — A4)
# --------------------------------------------------------------------------


def _check_delete_confirm(db_name: str | None, confirm: str | None) -> None:
    """Validasi nama konfirmasi hapus (A4).

    confirm_name opsional (revisi 2 Des 20:54, user: tidak perlu ketik
    nama). Bila confirm diberikan (tidak kosong), harus cocok dengan nama
    ONU di DB (case-insensitive) — tidak cocok -> 422. Bila tidak
    diberikan / kosong, validasi dilewati.
    """
    c = (confirm or "").strip().upper()
    if not c:
        return
    if c != (db_name or "").strip().upper():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Nama konfirmasi tidak cocok (diharapkan {db_name!r}).",
        )


@router.post("/onu/{onu_id}/delete", response_model=DeleteOut)
async def delete_onu(
    db: DB,
    user: AdminUser,
    onu_id: uuid.UUID,
    body: DeleteIn,
) -> DeleteOut:
    """Hapus (deregister) satu ONU. Destruktif — konfirmasi 1 lapis.

    Modal konfirmasi di UI menampilkan nama/PON/status + peringatan
    auto-re-register + internet pelanggan putus. confirm_name opsional
    (revisi 2 Des 20:54): bila diberikan, server memverifikasi cocok
    dengan nama ONU di DB (case-insensitive) — tidak cocok -> 422; bila
    tidak diberikan / kosong, validasi dilewati.

    TIDAK ada gate online-only (ONU offline justru kasus umum). SATU ONU
    per aksi — tidak ada batch delete (tidak ada endpoint batch; path hanya
    satu onu_id). Sraten ditolak. Audit action='delete_onu' (tidak bisa
    dihapus dari UI). Verifikasi 2x di service (cek langsung + 10 detik).
    """
    row = (
        await db.execute(
            tenant_scope(select(ONU, PON.port, PON.slot, OLT)
            .join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id)
            .where(ONU.id == onu_id), ONU, PON, OLT)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU tidak ditemukan")
    onu, pon_port, pon_slot, olt = row
    _reject_sraten(olt)
    _require_hsgq_epon(olt)
    # confirm_name opsional: hanya divalidasi bila diberikan (tidak kosong).
    _check_delete_confirm(onu.name, body.confirm_name)
    target = {
        "onu_id": onu.id,
        "pon_label": f"{pon_slot}/{pon_port}",
        "pon_port": pon_port,
        "onu_index": onu.onu_id,
        "serial_number": onu.serial_number,
        "name": onu.name,
        "status": onu.status.value if hasattr(onu.status, "value") else str(onu.status),
    }
    try:
        result = await run_blocking(
            delete_onu_blocking,
            olt=olt, target=target, performed_by=user.username,
        )
    except ProvisioningError as exc:
        result = {"result": "failed", "error": str(exc), "detail": {}}
    except Exception as exc:  # noqa: BLE001
        result = {"result": "failed", "error": str(exc), "detail": {}}
    _detail = result.get("detail") or {}
    await _insert_audit_rows(
        db,
        [
            {
                "preset_id": None,
                "olt_id": olt.id,
                "onu_id": str(onu.id),
                "pon_label": target["pon_label"],
                "onu_index": onu.onu_id,
                "onu_name": onu.name,
                "action": "delete_onu",
                "detail": _detail,
                "result": result["result"],
                "error": result.get("error"),
                "performed_by": user.username,
            }
        ],
    )
    await db.commit()
    return DeleteOut(
        onu_id=onu.id,
        pon_label=target["pon_label"],
        onu_index=onu.onu_id,
        onu_name=onu.name,
        result=result["result"],
        error=result.get("error"),
        reregistered=_detail.get("reregistered") if isinstance(_detail, dict) else None,
        note=_detail.get("note") if isinstance(_detail, dict) else None,
    )


# --------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------


@router.get("/audit", response_model=list[ProvisioningAuditOut])
async def provisioning_audit(
    db: DB,
    _: AdminUser,
    preset_id: uuid.UUID | None = Query(default=None),
    olt_id: uuid.UUID | None = Query(default=None),
    onu_id: uuid.UUID | None = Query(default=None),
    result: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[ProvisioningAuditOut]:
    stmt = tenant_scope(
        select(OnuProvisioningAudit)
        .order_by(OnuProvisioningAudit.created_at.desc())
        .limit(limit),
        OnuProvisioningAudit,
    )
    if preset_id:
        stmt = stmt.where(OnuProvisioningAudit.preset_id == preset_id)
    if olt_id:
        stmt = stmt.where(OnuProvisioningAudit.olt_id == olt_id)
    if onu_id:
        stmt = stmt.where(OnuProvisioningAudit.onu_id == onu_id)
    if result:
        stmt = stmt.where(OnuProvisioningAudit.result == result)
    rows = (await db.execute(stmt)).scalars().all()
    preset_names: dict[uuid.UUID, str] = {}
    olt_names: dict[uuid.UUID, str] = {}
    pids = {r.preset_id for r in rows if r.preset_id is not None}
    oids = {r.olt_id for r in rows if r.olt_id is not None}
    if pids:
        preset_names = dict(
            (
                await db.execute(
                    tenant_scope(select(OnuProvisioningPreset.id, OnuProvisioningPreset.name).where(
                        OnuProvisioningPreset.id.in_(pids)
                    ), OnuProvisioningPreset)
                )
            ).all()
        )
    if oids:
        olt_names = await _olt_names(db, oids)
    out: list[ProvisioningAuditOut] = []
    for r in rows:
        item = ProvisioningAuditOut.model_validate(r)
        item.preset_name = preset_names.get(r.preset_id) if r.preset_id else None
        item.olt_name = olt_names.get(r.olt_id) if r.olt_id else None
        out.append(item)
    return out


__all__ = ["router"]
