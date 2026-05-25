"""
Сервіс отримання незастосованих штрафних санкцій через внутрішній API.
"""
import os
import requests
from pathlib import Path
from dotenv import load_dotenv

# Завантажуємо .env з директорії файлу
load_dotenv(Path(__file__).parent / ".env")

def _cfg():
    """Читаємо конфіг щоразу — щоб підхоплювати оновлені cookies."""
    return {
        "base_url":  os.getenv("TB_BASE_URL", "http://10.9.19.250"),
        "code_sti":  os.getenv("TB_CODE_STI", "919"),
        "cookies":   os.getenv("TB_COOKIES", ""),
        "tb_sid":    os.getenv("TB_SID", ""),
    }

def _merge_tbsession(base: str, fresh_cookies: str) -> str:
    """Замінює TBSESSIONID в base на свіжий з fresh_cookies."""
    import re
    m = re.search(r"TBSESSIONID=([^;]+)", fresh_cookies or "")
    if not m:
        return base
    fresh_tb = m.group(1)
    cleaned = re.sub(r"TBSESSIONID=[^;]+;?\s*", "", base or "").strip("; ")
    return f"TBSESSIONID={fresh_tb}; {cleaned}" if cleaned else f"TBSESSIONID={fresh_tb}"


def _headers(cfg: dict) -> dict:
    # Беремо TBSESSIONID з session_manager, решту cookies з .env
    cookies = cfg["cookies"]
    tb_sid  = cfg["tb_sid"].strip("'\"")  # прибираємо лапки якщо є
    try:
        from session_manager import get_session
        sess = get_session()
        # Беремо свіжий TBSESSIONID завжди якщо є
        if sess.get("cookies"):
            cookies = _merge_tbsession(cookies, sess["cookies"])
        # TB_SID беремо тільки якщо сесія активна і SID валідний
        if sess.get("ok") and sess.get("tb_sid") and sess["tb_sid"] not in ("-1", ""):
            tb_sid = sess["tb_sid"]
    except Exception:
        pass

    return {
        "Accept":          "application/json, text/plain, */*",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "uk-UA,uk;q=0.9",
        "Connection":      "keep-alive",
        "Cookie":          cookies,
        "TB_SID":          tb_sid,
        "User-Agent":      "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0",
        "Referer":         f"{cfg['base_url']}/app/ui/ta/splatp/opened",
    }


def get_esv_sanctions(tin: str) -> dict:
    """
    Санкції по ЄСВ з taxblock API.
    Так само як get_sanctions але фільтрує тільки коди 710xxxxx.
    """
    cfg = _cfg()
    base = cfg["base_url"]
    result = {"ikp_list": [], "details": [], "total_sum": 0.0, "error": None}

    try:
        r1 = requests.get(
            f"{base}/app/api/ta/basic/splatp",
            params={"cSti": "9", "tin": tin, "st": "", "vb": "",
                    "shot": "", "src": "opened", "page": "0"},
            headers=_headers(cfg), timeout=15
        )
        r1.raise_for_status()
        data1 = r1.json()

        all_ikp = data1 if isinstance(data1, list) else data1.get("data", data1.get("content", []))
        # Тільки ЄСВ коди (71xxxxxx) і kf != 15
        ikp_list = [i for i in all_ikp
                    if str(i.get("kf", "")).strip() != "15"
                    and str(i.get("shot", "") or i.get("kbk", "") or "").startswith("71")]
        result["ikp_list"] = ikp_list

        details = []
        total = 0.0
        for ikp in ikp_list:
            idpmnt = ikp.get("idpmnt") or ikp.get("id") or ikp.get("IDPMNT")
            if not idpmnt:
                continue
            try:
                r2 = requests.get(
                    f"{base}/app/api/ta/basic/pa",
                    params={
                        "yearoper": "2026", "idpmnt": idpmnt,
                        "codeSti": cfg["code_sti"], "src": "opened",
                        "cardId": "KARTKA11", "full": "false",
                        "page": "0", "withoutCount": "false",
                    },
                    headers=_headers(cfg), timeout=15
                )
                r2.raise_for_status()
                data2 = r2.json()
                rows = data2.get("content", data2 if isinstance(data2, list) else [])
                for row in rows:
                    vidpa = str(row.get("VIDPA", ""))
                    if vidpa.startswith("М") or vidpa.startswith("M"):
                        continue
                    # Фільтруємо тільки ЄСВ коди
                    shot = str(row.get("KBK", "") or row.get("SHOT", "") or ikp.get("shot", "") or "")
                    if shot and not shot.startswith("71"):
                        continue
                    amount = float(row.get("ST17_0") or 0)
                    details.append({
                        "idpmnt":   idpmnt,
                        "ikp_name": ikp.get("namep") or ikp.get("name") or "",
                        "date":     row.get("DATEOPER", ""),
                        "code":     vidpa,
                        "amount":   amount,
                        "name":     row.get("NAMEVID", ""),
                        "descr":    row.get("TEMPL", ""),
                    })
                    total += amount
            except Exception as e:
                details.append({"idpmnt": idpmnt, "error": str(e), "amount": 0})

        result["details"]   = details
        result["total_sum"] = round(total, 2)

    except Exception as e:
        result["error"] = str(e)

    return result


def get_sanctions(tin: str) -> dict:
    """
    Повертає незастосовані штрафні санкції по ІПН.
    Два кроки: splatp → список ІКП (kf≠15) → pa → деталі.
    """
    cfg = _cfg()
    base = cfg["base_url"]
    result = {"ikp_list": [], "details": [], "total_sum": 0.0, "error": None}

    try:
        # Крок 1: список ІКП
        r1 = requests.get(
            f"{base}/app/api/ta/basic/splatp",
            params={"cSti": "9", "tin": tin, "st": "", "vb": "",
                    "shot": "", "src": "opened", "page": "0"},
            headers=_headers(cfg), timeout=15
        )
        r1.raise_for_status()
        data1 = r1.json()

        all_ikp = data1 if isinstance(data1, list) else data1.get("data", data1.get("content", []))
        # Фільтруємо kf != 15
        # kf!=15 і виключаємо ЄСВ коди (71xxxxxx) — вони в окремій функції
        ikp_list = [i for i in all_ikp
                    if str(i.get("kf", "")).strip() != "15"
                    and not str(i.get("shot", "") or i.get("kbk", "") or "").startswith("71")]
        result["ikp_list"] = ikp_list

        # Крок 2: деталі по кожній ІКП
        details = []
        total = 0.0
        for ikp in ikp_list:
            idpmnt = ikp.get("idpmnt") or ikp.get("id") or ikp.get("IDPMNT")
            if not idpmnt:
                continue
            try:
                r2 = requests.get(
                    f"{base}/app/api/ta/basic/pa",
                    params={
                        "yearoper":     "2026",
                        "idpmnt":       idpmnt,
                        "codeSti":      cfg["code_sti"],
                        "src":          "opened",
                        "cardId":       "KARTKA11",
                        "full":         "false",
                        "page":         "0",
                        "withoutCount": "false",
                    },
                    headers=_headers(cfg), timeout=15
                )
                r2.raise_for_status()
                data2 = r2.json()
                rows = data2.get("content", data2 if isinstance(data2, list) else [])

                # Шукаємо підсумковий рядок М (накопичена сума ШС)
                def _is_summary(row):
                    v = str(row.get("VIDPA",""))
                    # М може бути кирилична (U+041C) або латинська (U+004D)
                    return v and (v[0] in ("М", "M") or ord(v[0]) in (0x041C, 0x004D))

                summary = next((r for r in rows if _is_summary(r)), None)
                if summary:
                    amount = float(summary.get("ST17_0") or 0)
                    if amount > 0:
                        details.append({
                            "idpmnt":   idpmnt,
                            "ikp_name": ikp.get("namep") or ikp.get("name") or "",
                            "date":     summary.get("DATEOPER",""),
                            "code":     str(summary.get("VIDPA","")),
                            "amount":   amount,
                            "name":     "Загальна сума ШС",
                            "descr":    "",
                        })
                        total += amount
                else:
                    # Рядків М немає — ST17_0 накопичувальне, беремо максимум
                    max_amount = 0.0
                    max_row = None
                    for row in rows:
                        vidpa = str(row.get("VIDPA",""))
                        if vidpa.startswith("М") or vidpa.startswith("M"):
                            continue
                        amount = float(row.get("ST17_0") or 0)
                        if amount > max_amount:
                            max_amount = amount
                            max_row = row
                    if max_row and max_amount > 0:
                        details.append({
                            "idpmnt":   idpmnt,
                            "ikp_name": ikp.get("namep") or ikp.get("name") or "",
                            "date":     max_row.get("DATEOPER",""),
                            "code":     str(max_row.get("VIDPA","")),
                            "amount":   max_amount,
                            "name":     max_row.get("NAMEVID",""),
                            "descr":    max_row.get("TEMPL",""),
                        })
                        total += max_amount
            except Exception as e:
                details.append({"idpmnt": idpmnt, "error": str(e), "amount": 0})

        result["details"]   = details
        result["total_sum"] = round(total, 2)

    except Exception as e:
        result["error"] = str(e)

    return result
