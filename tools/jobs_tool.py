#!/usr/bin/env python3
"""jobs.json 维护工具（只用标准库）。

用法（在仓库根目录执行）：
  python3 tools/jobs_tool.py prune [--today YYYY-MM-DD] [--days 30] [--pending-days 7] [--drop-pending] [--dry-run]
      删除 postedAt 超过 --days 天的职位（刚好 30 天保留）。
      postedAt 为空（datePending）的职位：按 checkedAt（没有就用 firstSeen）计，超过 --pending-days 天的列出来；
      加 --drop-pending 才删除。
  python3 tools/jobs_tool.py known [--source 平台] [--check 文件或-]
      不加 --check：每行一个已收录网址。
      加 --check：读文件（或 stdin）里的网址，每行一个，只输出还没收录的。
  python3 tools/jobs_tool.py add 新职位.json --round 本轮updatedAt [--today YYYY-MM-DD] [--dry-run]
      新职位.json 可以是一条职位或职位数组。检查字段、日期、枚举值和 batch，
      跳过网址重复和同公司同职称重复，写入后把 jobs.json 的 updatedAt 设为 --round。
      batch 没写就补成 --round；写了但不等于 --round 就报错、整批不写入。
      firstSeen 没写就补成 --today。
  python3 tools/jobs_tool.py stats [--today YYYY-MM-DD]
      输出统计（只输出数字，不输出职位内容）。

jobs.json 一律用 json.dumps(..., ensure_ascii=False, indent=0) 写回，结尾不加换行。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import Counter
from urllib.parse import urlsplit, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS = os.path.join(ROOT, "jobs.json")
MYT = dt.timezone(dt.timedelta(hours=8))

REQUIRED = ["url", "source", "title", "company", "location", "region", "role",
            "sector", "postedAt", "salary", "summary", "requirements", "firstSeen", "batch"]
ENUMS = {
    "region": {"selangor", "kl", "other"},
    "role": {"sales", "japanese"},
    "sector": {"energy", "other"},
    "commissionType": {"yes", "only", ""},
}
SOURCES = {"JobStreet", "Maukerja", "Ricebowl", "Hiredly", "Indeed", "Michael Page",
           "Hays", "Jobstore", "MYFutureJobs", "foundit", "FastJobs", "Job Majestic", "Randstad"}
STR_OR_NULL = ["salary", "basic", "commission", "checkedAt"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$")


def load():
    with open(JOBS, encoding="utf-8") as f:
        return json.load(f)


def save(d):
    tmp = JOBS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False, indent=0))
    json.load(open(tmp, encoding="utf-8"))  # 写完再读一次，确认是合法 JSON
    os.replace(tmp, JOBS)


def today_of(a):
    if a.today:
        return dt.date.fromisoformat(a.today)
    return dt.datetime.now(MYT).date()


def norm_url(u):
    """比较用的网址：JobStreet 取 job id，Indeed 取 jk，MYFutureJobs 取 jobId，其他去掉 query、#、结尾斜线。"""
    u = (u or "").strip()
    p = urlsplit(u)
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/")
    if "jobstreet" in host:
        m = re.search(r"/job/(\d+)", path)
        if m:
            return "jobstreet:" + m.group(1)
    if "indeed" in host:
        jk = parse_qs(p.query).get("jk")
        if jk:
            return "indeed:" + jk[0]
    if "myfuturejobs" in host:
        jid = parse_qs(p.query).get("jobId")
        if jid:
            return "myfuturejobs:" + jid[0]
    return host + path.lower()


def key_ct(j):
    t = lambda s: re.sub(r"\s+", " ", (s or "").strip().lower())
    return (t(j.get("company")), t(j.get("title")))


def has_amount(s):
    return bool(re.search(r"\d", s or ""))


def days_since(s, today):
    try:
        return (today - dt.date.fromisoformat(s)).days
    except (TypeError, ValueError):
        return None


# ---------- prune ----------
def cmd_prune(a):
    d = load()
    today = today_of(a)
    keep, old, pend_over = [], [], []
    for j in d["jobs"]:
        if j.get("postedAt"):
            age = days_since(j["postedAt"], today)
            if age is not None and age > a.days:
                old.append(j)
                continue
        else:
            age = days_since(j.get("checkedAt") or j.get("firstSeen"), today)
            if age is not None and age > a.pending_days:
                pend_over.append(j)
                if a.drop_pending:
                    continue
        keep.append(j)
    print(f"今天 {today}；原有 {len(d['jobs'])} 条")
    print(f"发布超过 {a.days} 天：{len(old)} 条" + ("（未删除，dry-run）" if a.dry_run else "（已删除）"))
    for j in old:
        print(f"  - {j['postedAt']} {j['source']} {j['url']}")
    tag = "已删除" if a.drop_pending and not a.dry_run else "未删除，要重新核对"
    print(f"待核对日期超过 {a.pending_days} 天：{len(pend_over)} 条（{tag}）")
    for j in pend_over:
        print(f"  - checked {j.get('checkedAt') or j.get('firstSeen')} {j['source']} {j['url']}")
    if not a.dry_run and len(keep) != len(d["jobs"]):
        d["jobs"] = keep
        save(d)
    print(f"剩下 {len(keep) if not a.dry_run else len(d['jobs'])} 条")


# ---------- known ----------
def cmd_known(a):
    d = load()
    jobs = [j for j in d["jobs"] if not a.source or j["source"].lower() == a.source.lower()]
    if not a.check:
        for j in jobs:
            print(j["url"])
        return
    have = {norm_url(j["url"]) for j in d["jobs"]}
    src = sys.stdin if a.check == "-" else open(a.check, encoding="utf-8")
    seen, new = set(), 0
    for line in src:
        u = line.strip()
        if not u or u.startswith("#"):
            continue
        n = norm_url(u)
        if n in have or n in seen:
            continue
        seen.add(n)
        new += 1
        print(u)
    print(f"# 新网址 {new} 个", file=sys.stderr)


# ---------- add ----------
def validate(j, rnd, today):
    errs = []
    if not isinstance(j, dict):
        return ["不是 JSON 对象"]
    j.setdefault("firstSeen", today.isoformat())
    if not j.get("batch"):
        j["batch"] = rnd
    for k in REQUIRED:
        if k not in j:
            errs.append(f"缺字段 {k}")
    for k, allowed in ENUMS.items():
        if k in j and j[k] is not None and j[k] not in allowed:
            errs.append(f"{k}={j[k]!r} 不在 {sorted(allowed)}")
    if j.get("source") not in SOURCES:
        errs.append(f"source={j.get('source')!r} 不是已知平台（要新增平台先改脚本的 SOURCES）")
    if j.get("source") == "LinkedIn":
        errs.append("不收 LinkedIn")
    for k in ["url", "title", "company", "location", "summary"]:
        if k in j and not (isinstance(j[k], str) and j[k].strip()):
            errs.append(f"{k} 不能为空")
    if isinstance(j.get("url"), str) and not j["url"].startswith("https://"):
        errs.append("url 要以 https:// 开头")
    for k in STR_OR_NULL:
        if k in j and j[k] is not None and not isinstance(j[k], str):
            errs.append(f"{k} 要是字符串或 null")
    if re.search(r"未公开|不公开|not disclosed|undisclosed", j.get("salary") or "", re.I):
        errs.append("salary 没写薪资要留空 \"\"，不要写「未公开」")
    if j.get("batch") != rnd:
        errs.append(f"batch={j.get('batch')!r} 不等于本轮 {rnd}")
    if not DATE_RE.match(j.get("firstSeen") or ""):
        errs.append("firstSeen 要是 YYYY-MM-DD")
    pa = j.get("postedAt")
    if pa:
        if not DATE_RE.match(pa):
            errs.append("postedAt 要是 YYYY-MM-DD（马来西亚日期）")
        else:
            age = days_since(pa, today)
            if age is None or age < 0:
                errs.append(f"postedAt {pa} 在今天之后")
            elif age > 30:
                errs.append(f"postedAt {pa} 已超过 30 天，不收")
    else:
        if j.get("datePending") is not True:
            errs.append("postedAt 为空时要写 datePending: true")
        if not DATE_RE.match(j.get("checkedAt") or ""):
            errs.append("datePending 的职位要写 checkedAt（YYYY-MM-DD）")
    if j.get("role") == "sales" and j.get("commissionType") not in ("yes", "only"):
        errs.append("sales 职位要写 commissionType（yes／only）")
    if j.get("commissionType") == "only" and has_amount(j.get("basic")):
        errs.append("commissionType=only 但 basic 有金额")
    for k in ("contract", "jpBonus"):  # 合约工／日语只是加分（只在是的时候写 true）
        if k in j and not isinstance(j[k], bool):
            errs.append(f"{k} 要是 true/false")
    reqs = j.get("requirements")
    if not isinstance(reqs, list):
        errs.append("requirements 要是数组")
    else:
        for i, r in enumerate(reqs):
            if not isinstance(r, dict) or not isinstance(r.get("label"), str) or not r["label"].strip():
                errs.append(f"requirements[{i}] 要有 label")
            elif not isinstance(r.get("preferred"), bool):
                errs.append(f"requirements[{i}] 要有 preferred: true/false")
            elif "key" in r and not isinstance(r["key"], str):
                errs.append(f"requirements[{i}].key 要是字符串")
    return errs


def cmd_add(a):
    if not ISO_RE.match(a.round):
        sys.exit("--round 要写成 2026-11-29T15:30:00+08:00 这种格式")
    today = today_of(a)
    with open(a.file, encoding="utf-8") as f:
        new = json.load(f)
    if isinstance(new, dict):
        new = [new]
    d = load()
    have_url = {norm_url(j["url"]): j for j in d["jobs"]}
    have_ct = {key_ct(j): j for j in d["jobs"]}
    bad, added, skipped = [], [], []
    for i, j in enumerate(new):
        errs = validate(j, a.round, today)
        if errs:
            bad.append((i, j.get("url") if isinstance(j, dict) else None, errs))
            continue
        n, ct = norm_url(j["url"]), key_ct(j)
        if n in have_url:
            skipped.append((j["url"], "网址已收录"))
            continue
        if ct in have_ct:
            skipped.append((j["url"], f"同公司同职称已有：{have_ct[ct]['url']}"))
            continue
        have_url[n] = j
        have_ct[ct] = j
        added.append(j)
    for i, u, errs in bad:
        print(f"✗ 第 {i + 1} 条 {u}：" + "；".join(errs))
    for u, why in skipped:
        print(f"跳过 {u}（{why}）")
    if bad:
        sys.exit(f"有 {len(bad)} 条不合格，整批没有写入。改好再跑。")
    print(f"新增 {len(added)} 条，跳过 {len(skipped)} 条")
    if a.dry_run:
        print("dry-run：没有写入")
        return
    d["jobs"].extend(added)
    d["updatedAt"] = a.round
    save(d)
    print(f"已写入；updatedAt = {a.round}；共 {len(d['jobs'])} 条")


# ---------- stats ----------
def cmd_stats(a):
    d = load()
    today = today_of(a)
    J = d["jobs"]
    batches = sorted({j.get("batch") for j in J if j.get("batch")})
    latest = batches[-1] if batches else None
    print(f"updatedAt {d.get('updatedAt')}；共 {len(J)} 条；最新 batch {latest}（NEW {sum(j.get('batch') == latest for j in J)} 条）")
    for role in ("sales", "japanese"):
        R = [j for j in J if j.get("role") == role]
        main = [j for j in R if j.get("region") in ("selangor", "kl")]
        sal = sum(has_amount(j.get("salary")) for j in main)
        print(f"{role}: {len(R)} 条（雪兰莪＋吉隆坡 {len(main)}：写了薪资 {sal}、没写 {len(main) - sal}）")
    print("地区", dict(Counter(j.get("region") for j in J)))
    print("来源", dict(Counter(j.get("source") for j in J).most_common()))
    print("batch", dict(Counter(j.get("batch") or "(无)" for j in J)))
    pend = [j for j in J if not j.get("postedAt")]
    print(f"待核对日期 {len(pend)} 条；其中 checkedAt 超过 7 天 "
          f"{sum((days_since(j.get('checkedAt') or j.get('firstSeen'), today) or 0) > 7 for j in pend)} 条")
    ages = [days_since(j["postedAt"], today) for j in J if j.get("postedAt")]
    ages = [x for x in ages if x is not None]
    if ages:
        print(f"发布天数：最新 {min(ages)}、最旧 {max(ages)}；超过 30 天 {sum(x > 30 for x in ages)} 条；"
              f"21–30 天 {sum(21 < x <= 30 for x in ages)} 条")
    dup_u = [k for k, c in Counter(norm_url(j["url"]) for j in J).items() if c > 1]
    dup_ct = [k for k, c in Counter(key_ct(j) for j in J).items() if c > 1]
    print(f"重复网址 {len(dup_u)} 组；同公司同职称 {len(dup_ct)} 组")


def main():
    ap = argparse.ArgumentParser(description="jobs.json 维护工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prune")
    p.add_argument("--today")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--pending-days", type=int, default=7)
    p.add_argument("--drop-pending", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(f=cmd_prune)
    p = sub.add_parser("known")
    p.add_argument("--source")
    p.add_argument("--check")
    p.set_defaults(f=cmd_known)
    p = sub.add_parser("add")
    p.add_argument("file")
    p.add_argument("--round", required=True)
    p.add_argument("--today")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(f=cmd_add)
    p = sub.add_parser("stats")
    p.add_argument("--today")
    p.set_defaults(f=cmd_stats)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
