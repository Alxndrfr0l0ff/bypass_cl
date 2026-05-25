"""
БД: SQLite для даних застосунку + Oracle для борг/санкцій/адреса
"""
import os, json
from pathlib import Path
from sqlalchemy import (create_engine, text, Column, String, Float,
                        DateTime, Text, Integer, ForeignKey)
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool
from datetime import datetime

# ── SQLite ────────────────────────────────────────────────────────────────────
SQLITE_URL = "sqlite:///./webapp.db"
sqlite_engine = create_engine(
    SQLITE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool
)
SessionLocal = sessionmaker(bind=sqlite_engine, autocommit=False, autoflush=False)

class Base(DeclarativeBase):
    pass

class Protocol(Base):
    """Реєстр протоколів робочої групи"""
    __tablename__ = "protocols"
    id          = Column(Integer, primary_key=True, autoincrement=True)
    number      = Column(String(50), unique=True, index=True)  # напр. 14-пк
    date        = Column(String(20))
    description = Column(Text, default="")
    is_active   = Column(Integer, default=1)   # 1=активний
    created_at  = Column(DateTime, default=datetime.now)

class ProtocolItem(Base):
    """Прив'язка ІПН → протокол"""
    __tablename__ = "protocol_items"
    id              = Column(Integer, primary_key=True, autoincrement=True)
    protocol_number = Column(String(50), index=True)
    inn             = Column(String(20), index=True)

class TaxpayerPP(Base):
    __tablename__ = "taxpayer_pp"
    id             = Column(Integer, primary_key=True, autoincrement=True)
    inn            = Column(String(20), index=True)
    num            = Column(String(10))
    subdivision    = Column(Text)
    sign_date      = Column(String(20))
    inspector_sign = Column(Text)
    inspector_add  = Column(Text)
    comment        = Column(Text)
    objection      = Column(Text)
    obj_date_from  = Column(String(20))
    obj_date_to    = Column(String(20))
    obj_inspector  = Column(Text)
    notice_ref     = Column(Text)
    import_date    = Column(DateTime, default=datetime.now)
    # Позначка підписання (КЕП не використовується)
    signed         = Column(Integer, default=0)
    signed_by      = Column(String(100), default="")
    signed_at      = Column(DateTime)

class TaxpayerESV(Base):
    __tablename__ = "taxpayer_esv"
    id             = Column(Integer, primary_key=True, autoincrement=True)
    inn            = Column(String(20), index=True)
    num            = Column(String(10))
    subdivision    = Column(Text)
    sign_date      = Column(String(20))
    inspector_sign = Column(Text)
    inspector_add  = Column(Text)
    comment        = Column(Text)
    objection      = Column(Text)
    obj_date_from  = Column(String(20))
    obj_date_to    = Column(String(20))
    obj_inspector  = Column(Text)
    notice_ref     = Column(Text)
    import_date    = Column(DateTime, default=datetime.now)
    signed         = Column(Integer, default=0)
    signed_by      = Column(String(100), default="")
    signed_at      = Column(DateTime)

class TaxpayerStatus(Base):
    """Статус, пріоритет, нотатки, протокол"""
    __tablename__ = "taxpayer_status"
    inn             = Column(String(20), primary_key=True)
    full_name       = Column(Text, default="")
    address         = Column(Text, default="")
    department      = Column(String(20), default="")   # 13-03..13-08
    protocol_number = Column(String(50), default="")
    priority        = Column(Integer, default=2)   # 1=Високий 2=Середній 3=Низький
    status          = Column(String(50), default="нове")
    note            = Column(Text, default="")
    assigned        = Column(String(100), default="")
    updated_at      = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class DebtCache(Base):
    __tablename__ = "debt_cache"
    inn           = Column(String(20), primary_key=True)
    total_debt    = Column(Float, default=0.0)
    property_debt = Column(Float, default=0.0)
    rent_debt     = Column(Float, default=0.0)
    esv_debt      = Column(Float, default=0.0)
    updated_at    = Column(DateTime)

class ESVSanctionsCache(Base):
    """Кеш санкцій по ЄСВ з taxblock API"""
    __tablename__ = "esv_sanctions_cache"
    inn          = Column(String(20), primary_key=True)
    total_sum    = Column(Float, default=0.0)
    ikp_count    = Column(Integer, default=0)
    details_json = Column(Text, default="[]")
    updated_at   = Column(DateTime)

class SanctionsCache(Base):
    """Кеш санкцій з taxblock API"""
    __tablename__ = "sanctions_cache"
    inn         = Column(String(20), primary_key=True)
    total_sum   = Column(Float, default=0.0)
    ikp_count   = Column(Integer, default=0)
    details_json= Column(Text, default="[]")   # JSON рядків
    updated_at  = Column(DateTime)

def init_db():
    Base.metadata.create_all(bind=sqlite_engine)

def get_db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ── Oracle ────────────────────────────────────────────────────────────────────
_oracle_engine = None

def get_oracle_engine():
    global _oracle_engine
    if _oracle_engine:
        return _oracle_engine
    try:
        import oracledb
        oracledb.init_oracle_client(lib_dir=r"C:\oracle\instantclient_19_26")
        dsn = os.getenv("ORACLE_DSN", "oracle+oracledb://d55:ahjkjaa55@10.9.19.14:1521/db")
        _oracle_engine = create_engine(dsn, pool_pre_ping=True)
        return _oracle_engine
    except Exception as e:
        print(f"[Oracle] Недоступний: {e}")
        return None

PROPERTY_CODES = ("18010200","18010300","18010700","18010900","18011000","11011300")

def get_debt_data(inns: list) -> dict:
    engine = get_oracle_engine()
    if not engine or not inns:
        return {}
    placeholders = ",".join([f"'{i}'" for i in inns])
    codes_str    = ",".join([f"'{c}'" for c in PROPERTY_CODES])
    try:
        with engine.connect() as conn:
            r1 = conn.execute(text(f"SELECT tin, SUM(s_borg_t) FROM borg_ev_day_tm WHERE tin IN ({placeholders}) GROUP BY tin")).fetchall()
            r2 = conn.execute(text(f"SELECT tin, SUM(s_borg_t) FROM borg_ev_day_tm WHERE tin IN ({placeholders}) AND shot IN ({codes_str}) GROUP BY tin")).fetchall()
            r_rent = conn.execute(text(f"SELECT tin, SUM(s_borg_t) FROM borg_ev_day_tm WHERE tin IN ({placeholders}) AND shot='18010900' GROUP BY tin")).fetchall()
            # Борг ЄСВ (vb=70)
            r3 = conn.execute(text(f"SELECT tin, SUM(s_borg_t) FROM borg_ev_day_esv WHERE tin IN ({placeholders}) AND rdata=(SELECT MAX(rdata) FROM borg_ev_day_esv) AND vb=70 GROUP BY tin")).fetchall()

            # Санкції по ЄСВ (коди ('71010000', '71020000', '71030000', '71040000', '71050000'))
            esv_sanct_codes = ",".join([f"'{c}'" for c in ('71010000', '71020000', '71030000', '71040000', '71050000')])
            r4 = conn.execute(text(f"SELECT tin, SUM(s_borg_t) FROM borg_ev_day_tm WHERE tin IN ({placeholders}) AND shot IN ({esv_sanct_codes}) GROUP BY tin")).fetchall()
        total = {str(r[0]): float(r[1] or 0) for r in r1}
        prop  = {str(r[0]): float(r[1] or 0) for r in r2}
        rent  = {str(r[0]): float(r[1] or 0) for r in r_rent}
        esv   = {str(r[0]): float(r[1] or 0) for r in r3}
        result = {}
        for inn in set(total) | set(prop) | set(esv):
            result[inn] = {
                "total":    total.get(inn, 0),
                "property": prop.get(inn, 0),
                "rent":     rent.get(inn, 0),
                "esv":      esv.get(inn, 0),
            }
        return result
    except Exception as e:
        print(f"[Oracle debt] {e}")
        return {}

def get_taxpayer_info(inns: list) -> dict:
    """Повертає {inn: {full_name, address, id_katottg}}"""
    engine = get_oracle_engine()
    if not engine or not inns:
        return {}
    placeholders = ",".join([f"'{i}'" for i in inns])
    sql = f"""
        SELECT tin, full_name, adr(tin) as address, id_katottg
        FROM stsu.r21taxpay_u
        WHERE tin IN ({placeholders})
    """
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(sql)).fetchall()
        return {
            str(r[0]): {
                "full_name":   str(r[1] or ""),
                "address":     str(r[2] or ""),
                "id_katottg":  str(r[3] or ""),
            }
            for r in rows
        }
    except Exception as e:
        print(f"[Oracle taxpayer_info] {e}")
        return {}

# ── KATOTTG довідник ──────────────────────────────────────────────────────────
_katottg_map = None

def get_katottg_map() -> dict:
    global _katottg_map
    if _katottg_map is None:
        p = Path(__file__).parent / "katottg_map.json"
        if p.exists():
            with open(p, encoding="utf-8") as f:
                _katottg_map = json.load(f)
        else:
            _katottg_map = {}
    return _katottg_map

def katottg_to_dept(id_katottg: str) -> str:
    return get_katottg_map().get(str(id_katottg), "")

def get_debt_data_cached(inns: list, db_session) -> dict:
    """Читає борг з локального кешу SQLite."""
    if not inns:
        return {}
    rows = db_session.query(DebtCache).filter(DebtCache.inn.in_(inns)).all()
    return {r.inn: {'total': r.total_debt or 0, 'property': r.property_debt or 0, 'rent': r.rent_debt or 0, 'esv': r.esv_debt or 0} for r in rows}

def refresh_debt_cache(db_session) -> int:
    """Оновлює кеш боргу з Oracle для всіх платників."""
    from datetime import datetime
    inns = [r[0] for r in db_session.query(TaxpayerStatus.inn).all()]
    if not inns:
        return 0
    debts = get_debt_data(inns)
    count = 0
    for inn in inns:
        d = debts.get(inn, {})
        cache = db_session.query(DebtCache).filter(DebtCache.inn == inn).first()
        if not cache:
            cache = DebtCache(inn=inn)
            db_session.add(cache)
        cache.total_debt    = d.get('total', 0)
        cache.property_debt = d.get('property', 0)
        cache.rent_debt     = d.get('rent', 0)
        cache.esv_debt      = d.get('esv', 0)
        cache.updated_at    = datetime.now()
        count += 1
    db_session.commit()
    return count
