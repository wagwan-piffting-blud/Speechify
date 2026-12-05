#!/usr/bin/env python3
"""Drive viz/spfy_mcp.py over stdio the way Claude Code and Gemini do: list its tools, call each one, check the answers.
  python viz/check_mcp.py [--verbose]"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
VERBOSE = "--verbose" in sys.argv
fails = []


def check(ok, what, detail=""):
    print(f"   {'ok  ' if ok else 'FAIL'} {what}" + (f": {detail}" if detail and (VERBOSE or not ok) else ""))
    if not ok:
        fails.append(what)


async def call(s, name, **args):
    r = await s.call_tool(name, args)
    txt = "".join(getattr(c, "text", "") for c in r.content)
    try:
        data = json.loads(txt)
    except json.JSONDecodeError:
        data = {"_text": txt}
    if getattr(r, "isError", False) or getattr(r, "is_error", False):
        data = {"_error": txt}
    return data, len(txt)


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "spfy_mcp.py")])
    async with stdio_client(params) as (rd, wr):
        async with ClientSession(rd, wr) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            want = {"trace", "trace_rows", "trace_list", "trace_slot", "trace_diff", "voices", "voice_info", "unit",
                    "recording", "resolve", "recordings", "vin", "vcf"}
            check(want <= tools, "all tools listed", sorted(want - tools))

            v, n = await call(s, "voices")
            check(any(x["id"] == "en-US/tomnoaa" and x["s215"] for x in v.get("voices", [])), "voices", f"{n} chars")

            t, n = await call(s, "trace", text="The weather today will be partly cloudy.", voice="en-US/tom")
            check("rows" in t and t["stats"]["half_phones"] > 40, "trace tom 3.0.5", f"{t.get('_error') or t.get('stats')} {n} chars")
            if "rows" in t:
                r0 = next(r for r in t["rows"] if r.get("word") == "weather")
                check(r0["rec"] and r0["tc"] is not None and r0["rank"] is not None, "row has recording, cost, rank", r0)
                sl, n = await call(s, "trace_slot", id=t["id"], k=r0["k"], top=5)
                c = sl.get("candidates", [])
                check(len(c) >= 5 and "cost" in c[0] and abs(sum(c[0]["cost"][x] for x in ("pos", "flag", "ctx", "dur", "f0")) - c[0]["tc"]) < 0.01,
                      "trace_slot: components add up to the target cost", f"{c[:1]} {n} chars")
                again, _ = await call(s, "trace_rows", id=t["id"], offset=10, limit=5)
                check(len(again.get("rows", [])) == 5 and again["rows"][0]["k"] == 10, "trace_rows pages")
                lst, _ = await call(s, "trace_list", limit=3)
                check(any(x["id"] == t["id"] for x in lst.get("traces", [])), "trace_list has the new trace")

            d, n = await call(s, "trace_diff", text="The weather today will be partly cloudy.", voice="en-US/tomnoaa",
                              a={"s2m": False}, b={"s2m": True})
            check("n_diff" in d and not d["same_audio"] and d["n_diff"] > 0, "trace_diff 3.0.5 vs s2m on tomnoaa",
                  f"{d.get('_error') or (d.get('n_diff'), d.get('same_audio'))} {n} chars")

            same, _ = await call(s, "trace_diff", text="Hello there.", voice="en-US/tom", a={}, b={})
            check(same.get("same_audio") is True and same.get("n_diff") == 0, "trace_diff of two identical runs", same.get("_error"))

            s2, n = await call(s, "trace", text="The quick brown fox jumps.", voice="en-US/tomnoaa", s2m=True)
            info = s2.get("s2m_info") or {}
            check("rows" in s2 and s2["mode"]["s2m"] and info.get("made") == info.get("n_slots") and info.get("made"),
                  "trace tomnoaa s2m: the model chose every slot", f"{s2.get('_error') or info or s2.get('s2m_note')} {n} chars")
            sr = [r for r in s2.get("rows", []) if r.get("s2m")]
            check(sr and all("tc" not in r and r["s2m"].get("move") for r in sr), "s2m rows carry the selector's rank and move",
                  sr[:1])
            if sr:
                r = max(sr, key=lambda r: r["s2m"].get("rank") or 0)
                d, n = await call(s, "trace_slot", id=s2["id"], k=r["k"], top=5)
                sm = d.get("s2m", {})
                p = sm.get("path") or {}
                cands = sm.get("candidates", [])
                ok = (cands and all(x in cands[0] for x in ("local", "e", "uc", "td", "z", "rec"))
                      and any(c["uid"] == r["uid"] and c["rank"] == r["s2m"]["rank"] for c in cands)
                      and abs(min(p["stay"] if p.get("stay") is not None else 1e18, p["jump"] if p.get("jump") is not None else 1e18)
                              + p["own"] - p["cum"]) < 1e-3 * max(1.0, abs(p["cum"])))
                check(ok, "trace_slot s2m: candidates, the pick at its rank, cum = min(stay, jump) + own",
                      f"rank {r['s2m'].get('rank')} move {p.get('move')} {n} chars")
            d2, n = await call(s, "trace_diff", text="The quick brown fox jumps.", voice="en-US/tomnoaa",
                               a={"s2m": True}, b={"s2m": True, "env": {"SPFY_S215_SWAP": ""}})
            check(d2.get("same_audio") is True, "trace_diff s2m vs itself (env passed through)", d2.get("_error"))

            u, _ = await call(s, "unit", uid=50151, voice="en-US/tom")
            check(u.get("uid") == 50151 and u.get("rec_name"), "unit", u.get("_error"))
            rc, n = await call(s, "recording", key="date_010", voice="en-US/tom")
            check(rc.get("units") and rc.get("name", rc.get("rec_name")), "recording", f"{list(rc)[:8]} {n} chars")
            rs, _ = await call(s, "resolve", q="uid:100", voice="en-US/tom")
            check(rs.get("matches"), "resolve")
            rl, _ = await call(s, "recordings", voice="en-US/tom", q="weather", per_page=5)
            check(rl.get("items"), "recordings", list(rl)[:6])
            for table, p in (("chunks", None), ("units", {"phone": "aa", "per_page": 5}), ("prsl_lookup", {"uid": 50151}),
                             ("hash_partners", {"uid": 50151, "limit": 5}), ("search_words", {"q": "cloud"}),
                             ("tree_summary", {"tag": "durt"}), ("help", None)):
                x, n = await call(s, "vin", table=table, voice="en-US/tom", params=p)
                check("error" not in x and "_error" not in x, f"vin {table}", f"{str(x)[:200]} {n} chars")
            vc, n = await call(s, "vcf", voice="en-US/tom")
            check(vc.get("scalars") is not None and "xml" not in vc, "vcf", f"{n} chars")
            vi, n = await call(s, "voice_info", voice="en-US/crysmara")
            check(vi.get("n_units"), "voice_info", f"{n} chars")
    print(f"{len(fails)} failed" + (": " + ", ".join(fails) if fails else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
