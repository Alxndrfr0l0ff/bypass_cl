from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, distinct
from database import get_db_session, Protocol, ProtocolItem, TaxpayerPP, TaxpayerStatus
from pydantic import BaseModel
from typing import Optional
from datetime import datetime

router = APIRouter()

class ProtocolCreate(BaseModel):
    number:      str
    date:        str
    description: Optional[str] = ""
    is_active:   Optional[int] = 1

class ProtocolItemsAdd(BaseModel):
    inns: list[str]

@router.get("")
def list_protocols(db: Session = Depends(get_db_session)):
    protocols = db.query(Protocol).order_by(Protocol.created_at.desc()).all()
    result = []
    for p in protocols:
        total = db.query(func.count(ProtocolItem.id)).filter(
            ProtocolItem.protocol_number == p.number).scalar() or 0
        done = db.query(func.count(TaxpayerStatus.inn)).filter(
            TaxpayerStatus.protocol_number == p.number,
            TaxpayerStatus.status == "готово").scalar() or 0
        blocked = db.query(func.count(TaxpayerStatus.inn)).filter(
            TaxpayerStatus.protocol_number == p.number,
            TaxpayerStatus.status == "заблоковано").scalar() or 0
        result.append({
            "id":          p.id,
            "number":      p.number,
            "date":        p.date,
            "description": p.description,
            "is_active":   p.is_active,
            "total":       total,
            "done":        done,
            "blocked":     blocked,
            "in_progress": total - done - blocked,
            "pct_done":    round(done / total * 100) if total else 0,
        })
    return result

@router.post("")
def create_protocol(body: ProtocolCreate, db: Session = Depends(get_db_session)):
    existing = db.query(Protocol).filter(Protocol.number == body.number).first()
    if existing:
        raise HTTPException(400, f"Протокол {body.number} вже існує")
    p = Protocol(**body.model_dump())
    db.add(p)
    db.commit()
    return {"ok": True, "id": p.id}

@router.patch("/{number}/activate")
def set_active(number: str, db: Session = Depends(get_db_session)):
    # Деактивуємо всі
    db.query(Protocol).update({"is_active": 0})
    p = db.query(Protocol).filter(Protocol.number == number).first()
    if not p:
        raise HTTPException(404)
    p.is_active = 1
    db.commit()
    return {"ok": True}

@router.post("/{number}/items")
def add_items(number: str, body: ProtocolItemsAdd, db: Session = Depends(get_db_session)):
    p = db.query(Protocol).filter(Protocol.number == number).first()
    if not p:
        raise HTTPException(404)
    added = 0
    for inn in body.inns:
        exists = db.query(ProtocolItem).filter(
            ProtocolItem.protocol_number == number,
            ProtocolItem.inn == inn).first()
        if not exists:
            db.add(ProtocolItem(protocol_number=number, inn=inn))
            # Прив'язуємо до статусу
            st = db.query(TaxpayerStatus).filter(TaxpayerStatus.inn == inn).first()
            if st and not st.protocol_number:
                st.protocol_number = number
            added += 1
    db.commit()
    return {"ok": True, "added": added}

@router.get("/{number}/items")
def get_items(number: str, db: Session = Depends(get_db_session)):
    items = db.query(ProtocolItem).filter(ProtocolItem.protocol_number == number).all()
    inns = [i.inn for i in items]
    statuses = {s.inn: s for s in db.query(TaxpayerStatus).filter(TaxpayerStatus.inn.in_(inns)).all()}
    return [
        {
            "inn":        i.inn,
            "full_name":  statuses.get(i.inn, TaxpayerStatus()).full_name or "",
            "department": statuses.get(i.inn, TaxpayerStatus()).department or "",
            "status":     statuses.get(i.inn, TaxpayerStatus()).status or "нове",
            "priority":   statuses.get(i.inn, TaxpayerStatus()).priority or 2,
        }
        for i in items
    ]
