import asyncio, requests
from session_manager import refresh_session
asyncio.run(refresh_session())

from sanctions import _cfg, _headers
cfg = _cfg()

# Отримуємо IKP список
r = requests.get(cfg['base_url']+'/app/api/ta/basic/splatp',
    params={'cSti':'9','tin':'1517218106','st':'','vb':'','shot':'','src':'opened','page':'0'},
    headers=_headers(cfg), timeout=15)
ikps = [i for i in r.json().get('content', []) if str(i.get('kf','')).strip()!='15']

for ikp in ikps:
    idpmnt = ikp.get('idpmnt')
    r2 = requests.get(cfg['base_url']+'/app/api/ta/basic/pa',
        params={'yearoper':'2026','idpmnt':idpmnt,'codeSti':cfg['code_sti'],
                'src':'opened','cardId':'KARTKA11','full':'false','page':'0','withoutCount':'false'},
        headers=_headers(cfg), timeout=15)
    rows = r2.json().get('content', [])
    print(f"\nIKP {idpmnt[:15]} vb={ikp.get('vb')}:")
    for row in rows:
        print(f"  VIDPA={row.get('VIDPA')} ST17_0={row.get('ST17_0')} DATE={row.get('DATEOPER')}")