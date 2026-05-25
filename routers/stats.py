from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, distinct, text
from database import (get_db_session, TaxpayerPP, TaxpayerESV, TaxpayerStatus,
                      ProtocolItem, SanctionsCache, DebtCache)
from datetime import datetime, timedelta

router = APIRouter()

def _is_signed(sign_date):
    return sign_date and str(sign_date).strip() not in ("", "None", "\xa0")

def _has_obj(objection):
    return objection and str(objection).strip() not in ("", "None", "\xa0")

def _is_active_obj(row):
    """Активне заперечення: є текст + дата надання + відсутня дата зняття."""
    return (
        _has_obj(row.objection)
        and _is_signed(row.obj_date_from)
        and not _is_signed(row.obj_date_to)
    )

def _obj_cleared(row):
    """Заперечення знято: є дата зняття І є дата підпису."""
    return (
        _has_obj(row.objection)
        and _is_signed(row.obj_date_to)
        and _is_signed(row.sign_date)
    )

@router.get("")
def get_stats(protocol: str = Query(""), department: str = Query(""), db: Session = Depends(get_db_session)):

    # ── База ІПН з даними скрапера ────────────────────────────────────────────
    base_q = db.query(distinct(TaxpayerPP.inn))
    if protocol:
        pi_inns = [r[0] for r in db.query(ProtocolItem.inn).filter(
            ProtocolItem.protocol_number == protocol).all()]
        if not pi_inns:
            return _empty_stats()
        base_q = base_q.filter(TaxpayerPP.inn.in_(pi_inns))

    all_inns = [r[0] for r in base_q.all()]

    # Фільтр по відділу
    if department:
        dept_inns = {r[0] for r in db.query(TaxpayerStatus.inn).filter(
            TaxpayerStatus.department == department).all()}
        all_inns = [i for i in all_inns if i in dept_inns]

    total_with_data = len(all_inns)
    if not total_with_data:
        return _empty_stats()

    # ── Всі рядки ПП одним запитом ───────────────────────────────────────────
    pp_rows = db.query(TaxpayerPP).filter(TaxpayerPP.inn.in_(all_inns)).all()

    # Групуємо по ІПН
    from collections import defaultdict
    by_inn = defaultdict(list)
    for r in pp_rows:
        by_inn[r.inn].append(r)

    # ── Обчислюємо метрики ────────────────────────────────────────────────────
    fully_signed_inns   = set()
    active_obj_inns     = set()
    old_active_obj_inns = set()
    obj_cleared_inns    = set()
    one_year_ago        = datetime.now() - timedelta(days=365)

    for inn, rows in by_inn.items():
        signed_count = sum(1 for r in rows if _is_signed(r.sign_date))
        if signed_count == len(rows):
            fully_signed_inns.add(inn)

        for r in rows:
            if _is_active_obj(r):
                active_obj_inns.add(inn)
                try:
                    d = datetime.strptime(str(r.obj_date_from).strip(), "%d.%m.%Y")
                    if d < one_year_ago:
                        old_active_obj_inns.add(inn)
                except Exception:
                    pass
            # Знято, але ще не підписано (є дата зняття, але немає sign_date)
            if (_has_obj(r.objection) and _is_signed(r.obj_date_to)
                    and not _is_signed(r.sign_date)):
                obj_cleared_inns.add(inn)

    # ── Борг і санкції з кешу ────────────────────────────────────────────────
    debt_cache = {r.inn: r.total_debt for r in
        db.query(DebtCache).filter(DebtCache.inn.in_(all_inns)).all()}
    sanct_cache = {r.inn: r.total_sum for r in
        db.query(SanctionsCache).filter(SanctionsCache.inn.in_(all_inns)).all()}

    debt_no_obj = sum(1 for inn in all_inns
        if debt_cache.get(inn, 0) > 0 and inn not in active_obj_inns)
    sanct_no_obj = sum(1 for inn in all_inns
        if sanct_cache.get(inn, 0) > 0 and inn not in active_obj_inns)
    signed_with_debt = sum(1 for inn in fully_signed_inns
        if debt_cache.get(inn, 0) > 0)
    signed_with_sanct = sum(1 for inn in fully_signed_inns
        if sanct_cache.get(inn, 0) > 0)

    # ── По відділах ───────────────────────────────────────────────────────────
    statuses = {r.inn: r.department for r in
        db.query(TaxpayerStatus).filter(TaxpayerStatus.inn.in_(all_inns)).all()}

    dept_stats = defaultdict(lambda: {"total":0,"signed":0,"active_obj":0,"not_signed":0})
    for inn in all_inns:
        dept = statuses.get(inn) or "невизначено"
        dept_stats[dept]["total"] += 1
        if inn in fully_signed_inns:
            dept_stats[dept]["signed"] += 1
        else:
            dept_stats[dept]["not_signed"] += 1
        if inn in active_obj_inns:
            dept_stats[dept]["active_obj"] += 1

    # Кількість платників з кешем боргу (для індикатора актуальності)
    debt_cached_count = len(debt_cache)
    debt_cache_pct = round(debt_cached_count / total_with_data * 100) if total_with_data else 0

    return {
        "total_with_data":        total_with_data,
        "fully_signed":           len(fully_signed_inns),
        "not_fully_signed":       total_with_data - len(fully_signed_inns),
        "signed_pct":             round(len(fully_signed_inns)/total_with_data*100) if total_with_data else 0,
        "obj_cleared_not_signed": len(obj_cleared_inns),
        "signed_with_debt":       signed_with_debt,
        "signed_with_sanctions":  signed_with_sanct,
        "debt_no_objection":      debt_no_obj,
        "sanctions_no_objection": sanct_no_obj,
        "active_objections":      len(active_obj_inns),
        "old_active_objections":  len(old_active_obj_inns),
        "by_department":          dict(sorted(dept_stats.items())),
        "debt_cache_pct":         debt_cache_pct,
    }

def _empty_stats():
    return {
        "total_with_data":0,"fully_signed":0,"not_fully_signed":0,"signed_pct":0,
        "obj_cleared_not_signed":0,"signed_with_debt":0,"signed_with_sanctions":0,
        "debt_no_objection":0,"sanctions_no_objection":0,
        "active_objections":0,"old_active_objections":0,
        "by_department":{},"debt_cache_pct":0,
    }
