import os, json, asyncio, aiohttp

BASE = os.environ.get("ERLC_BASE_URL", "https://api.erlc.gg/v2")
KEY = os.environ["ERLC_API_KEY"]
HEADERS = {"Server-Key": KEY}


def sekil(x):
    # Sadece alan adlarını ve tiplerini gösterir
    if isinstance(x, dict):
        return {k: sekil(v) for k, v in list(x.items())[:25]}
    if isinstance(x, list):
        return [sekil(x[0])] if x else []
    return type(x).__name__


async def main():
    yollar = [
        "/server",
        "/server/players",
        "/server/killlogs",
        "/server/commandlogs",
        "/server?Players=true&KillLogs=true&CommandLogs=true",
    ]
    async with aiohttp.ClientSession(headers=HEADERS) as s:
        for yol in yollar:
            async with s.get(BASE + yol) as r:
                limit = {
                    k: v
                    for k, v in r.headers.items()
                    if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"
                }
                print("====", yol, r.status, limit)
                try:
                    veri = await r.json()
                except Exception:
                    print(await r.text())
                    continue
                print("ŞEKİL:", json.dumps(sekil(veri), ensure_ascii=False, indent=2))
                if isinstance(veri, list):
                    print("SON 3 KAYIT:", json.dumps(veri[-3:], ensure_ascii=False, indent=2))
                elif isinstance(veri, dict):
                    for k, v in veri.items():
                        if isinstance(v, list):
                            print(f"SON 3 KAYIT ({k}):", json.dumps(v[-3:], ensure_ascii=False, indent=2))


asyncio.run(main())
