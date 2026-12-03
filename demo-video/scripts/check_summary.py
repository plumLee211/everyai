"""hyperframes check 보고서(JSON)에서 오류·경고만 한 줄씩 요약한다. 사용: python3 scripts/check_summary.py <report.json>"""
import json, sys
d = json.load(open(sys.argv[1]))
seen = set()
def walk(o):
    if isinstance(o, dict):
        if "code" in o and "severity" in o:
            if o["severity"] in ("error", "warning"):
                key = (o["severity"], o["code"], o.get("selector"), round(o.get("time") or 0, 1))
                if key not in seen:
                    seen.add(key)
                    print(f'{o["severity"]:7} {o["code"]:28} t={o.get("time","")!s:8} {o.get("selector","")!s:28} {o.get("message","")[:170]}')
            return
        for v in o.values(): walk(v)
    elif isinstance(o, list):
        for v in o: walk(v)
walk(d)
print("ok:", d.get("ok"), "| errors/warnings:", sum(1 for k in seen if k[0]=="error"), "/", sum(1 for k in seen if k[0]=="warning"))
