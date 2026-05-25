from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, distinct
from database import (get_db_session, TaxpayerPP, TaxpayerESV, TaxpayerStatus,
                      ProtocolItem, get_debt_data, get_taxpayer_info, katottg_to_dept)
from sanctions import get_sanctions
from pydantic import BaseModel
from typing import Optional
from datetime import datetime

router = APIRouter()

class StatusUpdate(BaseModel):
    priority:        Optional[int] = None
    status:          Optional[str] = None
    note:            Optional[str] = None
    assigned:        Optional[str] = None
    full_name:       Optional[str] = None
    protocol_number: Optional[str] = None

class SignUpdate(BaseModel):
    table:    str   # "pp" або "esv"
    row_id:   int
    signed:   int   # 1=підписано, 0=скасувати
    signed_by: str = ""


@router.get("")
def list_taxpayers(
    db: Session = Depends(get_db_session),
    search:       str  = Query(""),
    status:       str  = Query(""),
    priority:     int  = Query(0),
    department:   str  = Query(""),
    protocol:     str  = Query(""),
    has_objection:  bool = Query(False),
    no_data:        bool = Query(False),
    metric:         str  = Query(""),   # фільтр з дашборду
    page:           int  = Query(1),
    per_page:     int  = Query(50),
):
    # Базовий запит — всі ІПН зі статусів (включаючи тих без ПП/ЄСВ)
    base = db.query(TaxpayerStatus.inn)

    if status:     base = base.filter(TaxpayerStatus.status == status)
    if priority:   base = base.filter(TaxpayerStatus.priority == priority)
    if department: base = base.filter(TaxpayerStatus.department == department)
    if protocol:   base = base.filter(TaxpayerStatus.protocol_number == protocol)

    if search:
        st_match = {r[0] for r in db.query(TaxpayerStatus.inn).filter(or_(
            TaxpayerStatus.inn.contains(search),
            TaxpayerStatus.full_name.contains(search),
        )).all()}
        pp_match = {r[0] for r in db.query(TaxpayerPP.inn).filter(or_(
            TaxpayerPP.subdivision.contains(search),
            TaxpayerPP.inspector_sign.contains(search),
        )).all()}
        base = base.filter(TaxpayerStatus.inn.in_(st_match | pp_match))

    if has_objection:
        obj_inns = {r[0] for r in db.query(TaxpayerPP.inn).filter(
            TaxpayerPP.objection != None,
            TaxpayerPP.objection != "",
            TaxpayerPP.objection != " ",
            TaxpayerPP.objection != "\xa0",
        ).all()}
        base = base.filter(TaxpayerStatus.inn.in_(obj_inns))

    all_inns = [r[0] for r in base.all()]

    # Фільтр "без даних скрапера" — немає рядків у TaxpayerPP
    if no_data:
        has_pp = {r[0] for r in db.query(TaxpayerPP.inn).distinct().all()}
        all_inns = [i for i in all_inns if i not in has_pp]
    # Фільтр по метриці з дашборду
    if metric:
        from database import DebtCache, ESVSanctionsCache, SanctionsCache
        all_pp = db.query(TaxpayerPP).filter(TaxpayerPP.inn.in_(all_inns)).all()
        from collections import defaultdict
        by_inn = defaultdict(list)
        for r in all_pp:
            by_inn[r.inn].append(r)

        def _signed(r): return r.sign_date and str(r.sign_date).strip() not in ("","None","\xa0")
        def _has_o(r):  return r.objection and str(r.objection).strip() not in ("","\xa0")
        def _cleared(r): return _has_o(r) and r.obj_date_to and str(r.obj_date_to).strip() not in ("","\xa0")

        debts_m   = {r.inn: r.total_debt    for r in db.query(DebtCache).filter(DebtCache.inn.in_(all_inns)).all()}
        prop_m    = {r.inn: r.property_debt  for r in db.query(DebtCache).filter(DebtCache.inn.in_(all_inns)).all()}
        esv_m     = {r.inn: r.esv_debt       for r in db.query(DebtCache).filter(DebtCache.inn.in_(all_inns)).all()}
        esv_s_m   = {r.inn: r.total_sum      for r in db.query(ESVSanctionsCache).filter(ESVSanctionsCache.inn.in_(all_inns)).all()}
        pp_sanct  = {r.inn: r.total_sum      for r in db.query(SanctionsCache).filter(SanctionsCache.inn.in_(all_inns)).all()}

        def fully_signed(inn):
            rows = by_inn.get(inn, [])
            return rows and all(_signed(r) for r in rows)

        def has_active_obj(inn):
            return any(_has_o(r) and not _cleared(r) for r in by_inn.get(inn, []))

        filtered = []
        for inn in all_inns:
            rows = by_inn.get(inn, [])
            match = False
            if metric == "not_signed":
                match = not fully_signed(inn)
            elif metric == "obj_cleared":
                match = any(_cleared(r) and not _signed(r) for r in rows)
            elif metric == "active_obj":
                match = has_active_obj(inn)
            elif metric == "old_obj":
                from datetime import datetime, timedelta
                for r in rows:
                    if _has_o(r) and not _cleared(r) and r.obj_date_from:
                        try:
                            d = datetime.strptime(str(r.obj_date_from).strip(), "%d.%m.%Y")
                            if d < datetime.now() - timedelta(days=365):
                                match = True
                        except: pass
            elif metric == "debt_no_obj":
                match = (debts_m.get(inn, 0) or 0) > 0 and not has_active_obj(inn)
            elif metric == "sanct_no_obj":
                match = (pp_sanct.get(inn, 0) or 0) > 0 and not has_active_obj(inn)
            elif metric == "signed_debt":
                match = fully_signed(inn) and (debts_m.get(inn, 0) or 0) > 0
            elif metric == "esv_debt_no_obj":
                match = (esv_m.get(inn, 0) or 0) > 0 and not has_active_obj(inn)
            elif metric == "esv_sanct_no_obj":
                match = (esv_s_m.get(inn, 0) or 0) > 0 and not has_active_obj(inn)
            if match:
                filtered.append(inn)
        all_inns = filtered

    total = len(all_inns)
    paged = all_inns[(page-1)*per_page : page*per_page]

    statuses = {r.inn: r for r in db.query(TaxpayerStatus).filter(TaxpayerStatus.inn.in_(paged)).all()}
    # Борг з локального кешу (швидко)
    from database import get_debt_data_cached, DebtCache
    debts = get_debt_data_cached(paged, db)
    # Якщо кеш порожній — підтягуємо з Oracle
    if not debts:
        debts = get_debt_data(paged)

    # Санкції з кешу (без запиту до API)
    from database import SanctionsCache, ESVSanctionsCache
    sanctions_cache = {
        r.inn: {"total_sum": r.total_sum, "updated_at": r.updated_at.strftime("%d.%m.%Y %H:%M") if r.updated_at else None}
        for r in db.query(SanctionsCache).filter(SanctionsCache.inn.in_(paged)).all()
    }
    esv_sanctions_cache = {
        r.inn: r.total_sum
        for r in db.query(ESVSanctionsCache).filter(ESVSanctionsCache.inn.in_(paged)).all()
    }

    results = []
    for inn in paged:
        pp_rows = db.query(TaxpayerPP).filter(TaxpayerPP.inn == inn).all()
        has_obj = any(
            r.objection and r.objection.strip() not in ("", "\xa0")
            for r in pp_rows
        )
        # Рахуємо реально підписані — по наявності sign_date зі скрапера
        pp_signed = sum(1 for r in pp_rows
            if r.sign_date and str(r.sign_date).strip() not in ("", "None", "\xa0"))
        st = statuses.get(inn)
        debt_data = debts.get(inn, {})
        # ESV rows
        # Підрозділи погашення боргу — ПП
        DEBT_KEYWORDS = ("погашення боргу", "погашення заборгованості")
        debt_pp_rows   = [r for r in pp_rows if r.subdivision and
                          any(k in r.subdivision.lower() for k in DEBT_KEYWORDS)]
        debt_pp_total  = len(debt_pp_rows)
        debt_pp_signed = sum(1 for r in debt_pp_rows
            if r.sign_date and str(r.sign_date).strip() not in ("", "None", "\xa0"))

        esv_rows_inn = db.query(TaxpayerESV).filter(TaxpayerESV.inn == inn).all()
        esv_signed = sum(1 for r in esv_rows_inn
            if r.sign_date and str(r.sign_date).strip() not in ("", "None", "\xa0"))

        # Підрозділи погашення боргу — ЄСВ
        debt_esv_rows   = [r for r in esv_rows_inn if r.subdivision and
                           any(k in r.subdivision.lower() for k in DEBT_KEYWORDS)]
        debt_esv_total  = len(debt_esv_rows)
        debt_esv_signed = sum(1 for r in debt_esv_rows
            if r.sign_date and str(r.sign_date).strip() not in ("", "None", "\xa0"))
        results.append({
            "inn":            inn,
            "full_name":      st.full_name  if st else "",
            "address":        st.address    if st else "",
            "department":     st.department if st else "",
            "protocol":       st.protocol_number if st else "",
            "pp_count":        len(pp_rows),
            "pp_signed":       pp_signed,
            "debt_pp_total":   debt_pp_total,
            "debt_pp_signed":  debt_pp_signed,
            "esv_count":       len(esv_rows_inn),
            "esv_signed":      esv_signed,
            "debt_esv_total":  debt_esv_total,
            "debt_esv_signed": debt_esv_signed,
            "has_objection":  has_obj,
            "debt":           debt_data.get("total", 0),
            "property_debt":  debt_data.get("property", 0),
            "rent_debt":      debt_data.get("rent", 0),
            "esv_debt":       debt_data.get("esv", 0),
            "esv_sanctions":  esv_sanctions_cache.get(inn),
            "priority":       st.priority if st else 2,
            "status":         st.status   if st else "нове",
            "note":           st.note     if st else "",
            "assigned":       st.assigned if st else "",
            "sanctions_sum":  sanctions_cache.get(inn, {}).get("total_sum", None),
            "sanctions_date": sanctions_cache.get(inn, {}).get("updated_at", None),
            "has_data":       len(pp_rows) > 0,
        })

    return {"total": total, "page": page, "per_page": per_page, "items": results}


@router.get("/{inn}")
def get_taxpayer(inn: str, with_sanctions: bool = Query(False),
                 db: Session = Depends(get_db_session)):
    pp  = db.query(TaxpayerPP).filter(TaxpayerPP.inn == inn).all()
    esv = db.query(TaxpayerESV).filter(TaxpayerESV.inn == inn).all()
    if not pp and not esv:
        raise HTTPException(status_code=404, detail="Не знайдено")

    st    = db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).first()
    from database import get_debt_data_cached, DebtCache
    debt_map = get_debt_data_cached([inn], db)
    if not debt_map:
        debt_map = get_debt_data([inn])
    debts = debt_map  # keep name for compatibility

    # Oracle: адреса, назва, відділ (якщо ще не збережені)
    oracle_info = {}
    if not (st and st.full_name):
        info = get_taxpayer_info([inn])
        oracle_info = info.get(inn, {})
        if oracle_info and st:
            dept = katottg_to_dept(oracle_info.get("id_katottg", ""))
            db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).update({
                "full_name":  oracle_info.get("full_name", ""),
                "address":    oracle_info.get("address", ""),
                "department": dept,
            })
            db.commit()
            db.refresh(st)

    # Санкції ПП та ЄСВ — з кешу або з API
    sanctions = None
    esv_sanctions = None
    if with_sanctions:
        from database import SanctionsCache, ESVSanctionsCache
        from sanctions import get_esv_sanctions
        import json as _json

        # ПП санкції
        fresh = get_sanctions(inn)
        cache = db.query(SanctionsCache).filter(SanctionsCache.inn == inn).first()
        if not cache:
            cache = SanctionsCache(inn=inn)
            db.add(cache)
        cache.total_sum    = fresh.get("total_sum", 0)
        cache.ikp_count    = len(fresh.get("ikp_list", []))
        cache.details_json = _json.dumps(fresh.get("details", []), ensure_ascii=False)
        cache.updated_at   = datetime.now()

        # ЄСВ санкції
        fresh_esv = get_esv_sanctions(inn)
        esv_cache = db.query(ESVSanctionsCache).filter(ESVSanctionsCache.inn == inn).first()
        if not esv_cache:
            esv_cache = ESVSanctionsCache(inn=inn)
            db.add(esv_cache)
        esv_cache.total_sum    = fresh_esv.get("total_sum", 0)
        esv_cache.ikp_count    = len(fresh_esv.get("ikp_list", []))
        esv_cache.details_json = _json.dumps(fresh_esv.get("details", []), ensure_ascii=False)
        esv_cache.updated_at   = datetime.now()

        db.commit()
        sanctions = fresh
        esv_sanctions = fresh_esv

    def row_dict(r):
        return {c.name: getattr(r, c.name) for c in r.__table__.columns}

    return {
        "inn":         inn,
        "status":      row_dict(st) if st else {},
        "debt":          debt_map.get(inn, {}).get("total", 0),
        "property_debt": debt_map.get(inn, {}).get("property", 0),
        "rent_debt":     debt_map.get(inn, {}).get("rent", 0),
        "esv_debt":      debt_map.get(inn, {}).get("esv", 0),
        "esv_sanctions": debt_map.get(inn, {}).get("esv_sanct", 0),
        "pp_rows":     [row_dict(r) for r in pp],
        "esv_rows":    [row_dict(r) for r in esv],
        "sanctions":     sanctions,
        "esv_sanctions": esv_sanctions,
    }


@router.patch("/{inn}/status")
def update_status(inn: str, body: StatusUpdate, db: Session = Depends(get_db_session)):
    st = db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).first()
    if not st:
        st = TaxpayerStatus(inn=inn)
        db.add(st)
    for field, val in body.model_dump(exclude_none=True).items():
        setattr(st, field, val)
    st.updated_at = datetime.now()
    db.commit()
    return {"ok": True}


@router.patch("/{inn}/sign")
def sign_row(inn: str, body: SignUpdate, db: Session = Depends(get_db_session)):
    Model = TaxpayerPP if body.table == "pp" else TaxpayerESV
    row = db.query(Model).filter(Model.id == body.row_id, Model.inn == inn).first()
    if not row:
        raise HTTPException(status_code=404)
    row.signed    = body.signed
    row.signed_by = body.signed_by
    row.signed_at = datetime.now() if body.signed else None
    db.commit()
    return {"ok": True}
