from fastapi import APIRouter, UploadFile, File, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func
from database import (get_db_session, TaxpayerPP, TaxpayerESV, TaxpayerStatus,
                      get_taxpayer_info, katottg_to_dept)
import pandas as pd
import io

router = APIRouter()

COLS = ["inn","num","subdivision","sign_date","inspector_sign","inspector_add",
        "comment","objection","obj_date_from","obj_date_to","obj_inspector","notice_ref"]

def _clean(val):
    if pd.isna(val): return None
    # Числа в Excel зберігаються як float (напр. 3144808616.0) — конвертуємо в int
    if isinstance(val, (int, float)):
        try:
            if float(val) == int(float(val)):
                return str(int(float(val)))
        except (ValueError, OverflowError):
            pass
    s = str(val).strip()
    if s in ("nan", "None", ""): return None
    # Рядок вигляду "3144808616.0"
    try:
        f = float(s)
        if f == int(f):
            return str(int(f))
    except (ValueError, OverflowError):
        pass
    return s

def _import_df(df: pd.DataFrame, model_cls, db: Session, protocol: str = "") -> int:
    count = 0
    inns_added = set()
    for _, row in df.iterrows():
        obj = model_cls()
        for i, col in enumerate(COLS):
            if i < len(df.columns):
                setattr(obj, col, _clean(row.iloc[i]))
        db.add(obj)
        count += 1
        inn = _clean(row.iloc[0])
        if inn:
            inns_added.add(inn)
    db.commit()

    # Ensure TaxpayerStatus + Oracle enrichment
    oracle_info = get_taxpayer_info(list(inns_added))
    for inn in inns_added:
        st = db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).first()
        info = oracle_info.get(inn, {})
        dept = katottg_to_dept(info.get("id_katottg", ""))
        if not st:
            st = TaxpayerStatus(
                inn=inn,
                full_name=info.get("full_name", ""),
                address=info.get("address", ""),
                department=dept,
                protocol_number=protocol,
            )
            db.add(st)
        else:
            if info.get("full_name") and not st.full_name:
                st.full_name = info["full_name"]
            if info.get("address") and not st.address:
                st.address = info["address"]
            if dept and not st.department:
                st.department = dept
            # Оновлюємо протокол навіть якщо вже є — щоб обидва файли (tax+esv)
            # прив'язувались до одного протоколу
            if protocol:
                st.protocol_number = protocol
    db.commit()
    return count

@router.post("/pp")
async def import_pp(
    file: UploadFile = File(...),
    protocol: str = "",
    mode: str = "replace",   # replace=замінити старі | append=додати
    db: Session = Depends(get_db_session)
):
    content = await file.read()
    df = pd.read_excel(io.BytesIO(content), header=0)
    if mode == "replace":
        # Видаляємо старі рядки ПП для цих ІПН
        inns = [_clean(df.iloc[i, 0]) for i in range(len(df))]
        inns = [i for i in inns if i]
        if inns:
            placeholders = inns
            for inn in placeholders:
                db.query(TaxpayerPP).filter(TaxpayerPP.inn == inn).delete()
            db.commit()
    count = _import_df(df, TaxpayerPP, db, protocol)
    return {"imported": count, "table": "pp", "mode": mode}

@router.post("/esv")
async def import_esv(
    file: UploadFile = File(...),
    protocol: str = "",
    mode: str = "replace",
    db: Session = Depends(get_db_session)
):
    content = await file.read()
    df = pd.read_excel(io.BytesIO(content), header=0)
    if mode == "replace":
        inns = [_clean(df.iloc[i, 0]) for i in range(len(df))]
        inns = [i for i in inns if i]
        if inns:
            for inn in inns:
                db.query(TaxpayerESV).filter(TaxpayerESV.inn == inn).delete()
            db.commit()
    count = _import_df(df, TaxpayerESV, db, protocol)
    return {"imported": count, "table": "esv", "mode": mode}

@router.get("/session-status")
async def session_status():
    """Статус поточної сесії taxblock"""
    from session_manager import get_session, refresh_session
    sess = get_session()
    return {
        "ok":      sess["ok"],
        "updated": sess["updated"],
        "has_cookies": bool(sess["cookies"]),
        "has_sid":     bool(sess["tb_sid"]),
    }

@router.post("/session-refresh")
async def session_force_refresh():
    """Примусове оновлення сесії"""
    from session_manager import refresh_session
    ok = await refresh_session()
    return {"ok": ok}

@router.post("/debt-refresh")
async def debt_refresh(db: Session = Depends(get_db_session)):
    """Оновлює кеш боргу з Oracle"""
    from database import refresh_debt_cache
    count = refresh_debt_cache(db)
    return {"updated": count}

@router.post("/sanctions-refresh-all")
async def sanctions_refresh_all(
    protocol: str = "",
    db: Session = Depends(get_db_session)
):
    """Оновлює санкції по всіх платниках (або по протоколу)"""
    import json as _json
    from database import TaxpayerStatus, SanctionsCache, ProtocolItem
    from sanctions import get_sanctions
    from datetime import datetime

    # Отримуємо список ІПН
    if protocol:
        inns = [r[0] for r in db.query(ProtocolItem.inn).filter(
            ProtocolItem.protocol_number == protocol).all()]
    else:
        inns = [r[0] for r in db.query(TaxpayerStatus.inn).all()]

    updated = 0
    errors = 0
    for inn in inns:
        try:
            data = get_sanctions(inn)
            cache = db.query(SanctionsCache).filter(SanctionsCache.inn == inn).first()
            if not cache:
                cache = SanctionsCache(inn=inn)
                db.add(cache)
            cache.total_sum    = data.get("total_sum", 0)
            cache.ikp_count    = len(data.get("ikp_list", []))
            cache.details_json = _json.dumps(data.get("details", []), ensure_ascii=False)
            cache.updated_at   = datetime.now()
            updated += 1
        except Exception as e:
            errors += 1
        if updated % 10 == 0:
            db.commit()
    db.commit()
    return {"updated": updated, "errors": errors, "total": len(inns)}

@router.get("/debug")
async def debug(db: Session = Depends(get_db_session)):
    pp_count  = db.query(TaxpayerPP).count()
    esv_count = db.query(TaxpayerESV).count()
    st_count  = db.query(TaxpayerStatus).count()
    # Перші 5 рядків повністю
    sample_rows = []
    for r in db.query(TaxpayerPP).limit(5).all():
        sample_rows.append({
            "inn": r.inn, "num": r.num,
            "subdivision": (r.subdivision or "")[:40],
            "sign_date": r.sign_date,
        })
    unique_inns = db.query(func.count(TaxpayerPP.inn.distinct())).scalar()
    return {
        "pp_rows": pp_count,
        "esv_rows": esv_count,
        "statuses": st_count,
        "unique_inns": unique_inns,
        "sample_rows": sample_rows,
    }

@router.post("/inn-list")
async def import_inn_list(
    file: UploadFile = File(...),
    protocol: str = "",
    db: Session = Depends(get_db_session)
):
    """Імпорт простого переліку ІПН з протоколу (без даних ПП/ЄСВ)"""
    content = await file.read()
    # Читаємо перший стовпець — ІПН
    df = pd.read_excel(io.BytesIO(content), header=None, dtype=str)
    inns = df.iloc[:, 0].dropna().str.strip().tolist()
    # Фільтруємо — тільки числові ІПН (пропускаємо заголовки типу "Р.н.о.к.п.п.")
    inns = [_clean(i) for i in inns if _clean(i) and str(_clean(i)).isdigit()]

    oracle_info = get_taxpayer_info(inns)
    added, existed = 0, 0
    for inn in inns:
        st = db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).first()
        info = oracle_info.get(inn, {})
        dept = katottg_to_dept(info.get("id_katottg", ""))
        if not st:
            st = TaxpayerStatus(
                inn=inn,
                full_name=info.get("full_name", ""),
                address=info.get("address", ""),
                department=dept,
                protocol_number=protocol,
            )
            db.add(st)
            added += 1
        else:
            if protocol: st.protocol_number = protocol
            if info.get("full_name") and not st.full_name:
                st.full_name = info["full_name"]
            if info.get("address") and not st.address:
                st.address = info["address"]
            if dept and not st.department:
                st.department = dept
            existed += 1
    db.commit()

    # Також додаємо до protocol_items
    if protocol:
        from database import ProtocolItem
        for inn in inns:
            ex = db.query(ProtocolItem).filter(
                ProtocolItem.protocol_number == protocol,
                ProtocolItem.inn == inn
            ).first()
            if not ex:
                db.add(ProtocolItem(protocol_number=protocol, inn=inn))
        db.commit()

    return {"added": added, "existed": existed, "total": len(inns)}

@router.post("/check-excel")
async def check_excel(file: UploadFile = File(...)):
    """Перевірити структуру Excel перед імпортом"""
    content = await file.read()
    df = pd.read_excel(io.BytesIO(content), header=0)
    return {
        "total_rows": len(df),
        "columns": df.columns.tolist(),
        "first_3_rows": df.head(3).fillna("").astype(str).values.tolist(),
    }

@router.delete("/clear")
async def clear_data(db: Session = Depends(get_db_session)):
    db.query(TaxpayerPP).delete()
    db.query(TaxpayerESV).delete()
    db.commit()
    return {"ok": True}

@router.delete("/clear-all")
async def clear_all_data(db: Session = Depends(get_db_session)):
    """Повне очищення включаючи статуси та прив'язки до протоколів"""
    from database import TaxpayerStatus, ProtocolItem, SanctionsCache
    db.query(TaxpayerPP).delete()
    db.query(TaxpayerESV).delete()
    db.query(TaxpayerStatus).delete()
    db.query(ProtocolItem).delete()
    db.query(SanctionsCache).delete()
    db.commit()
    return {"ok": True}
