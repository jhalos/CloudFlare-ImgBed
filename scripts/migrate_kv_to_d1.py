#!/usr/bin/env python3
"""Copy CloudFlare-ImgBed data KV img_url -> D1 imgbed. KV untouched.
Dry-run by default; set APPLY=1 to write. Uses CF API token/account from env."""
import json, os, sys, urllib.request, urllib.parse

TOKEN=os.environ["CLOUDFLARE_API_TOKEN"]; ACCT=os.environ["CLOUDFLARE_ACCOUNT_ID"]
APPLY=os.environ.get("APPLY")=="1"
BASE=f"https://api.cloudflare.com/client/v4/accounts/{ACCT}"
def api(path, method="GET", data=None, raw=False):
    req=urllib.request.Request(BASE+path, method=method,
        headers={"Authorization":f"Bearer {TOKEN}","Content-Type":"application/json"},
        data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(req) as r: body=r.read()
    except urllib.error.HTTPError as e:
        print("API error",e.code,e.read().decode()[:500]); raise
    return body if raw else json.loads(body)

# discover namespace + database by name
ns=[n for n in api("/storage/kv/namespaces?per_page=100")["result"] if n["title"]=="img_url"]
db=[d for d in api("/d1/database?per_page=100")["result"] if d["name"]=="imgbed"]
assert ns and db, f"not found ns={bool(ns)} db={bool(db)}"
NS, DB = ns[0]["id"], db[0]["uuid"]
print(f"KV img_url={NS[:8]}… D1 imgbed={DB[:8]}… apply={APPLY}")

def d1(sql, params=None):
    return api(f"/d1/database/{DB}/query","POST",{"sql":sql,"params":params or []})

# list all KV keys with metadata
keys=[]; cursor=None
while True:
    q=f"/storage/kv/namespaces/{NS}/keys?limit=1000"+(f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
    r=api(q); keys+=r["result"]; cursor=r.get("result_info",{}).get("cursor")
    if not cursor: break
files=[k for k in keys if not k["name"].startswith("manage@")]
settings=[k for k in keys if k["name"].startswith("manage@")]
print(f"KV total={len(keys)} files={len(files)} manage@={len(settings)}")
for k in settings: print(" setting:",k["name"])
if not APPLY:
    print("DRY RUN — nothing written"); sys.exit(0)

# init schema (idempotent)
init=open("database/init.sql").read()
init=init.split("CREATE TRIGGER")[0]
for stmt in [s.strip() for s in init.split(";") if s.strip() and not all(l.strip().startswith("--") or not l.strip() for l in s.splitlines())]:
    d1(stmt)
print("schema ok")

def kv_value(name):
    return api(f"/storage/kv/namespaces/{NS}/values/{urllib.parse.quote(name,safe='')}",raw=True).decode("utf-8","replace")

n=0
for k in files:
    meta=k.get("metadata") or {}
    val=kv_value(k["name"])
    d1("INSERT OR REPLACE INTO files (id,value,metadata,file_name,file_type,file_size,upload_ip,upload_address,list_type,timestamp,label,directory,channel,channel_name,tg_file_id,tg_chat_id,tg_bot_token,tags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
       [k["name"],val,json.dumps(meta),meta.get("FileName"),meta.get("FileType"),str(meta.get("FileSize","")),meta.get("UploadIP"),meta.get("UploadAddress"),meta.get("ListType"),meta.get("TimeStamp"),meta.get("Label"),meta.get("Directory"),meta.get("Channel"),meta.get("ChannelName"),meta.get("TgFileId"),meta.get("TgChatId"),meta.get("TgBotToken"),json.dumps(meta.get("Tags")) if meta.get("Tags") else None])
    n+=1
print(f"files written={n}")
m=0
for k in settings:
    if "@index" in k["name"]: continue  # old KV index chunks, D1 uses native indexes
    d1("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)",[k["name"],kv_value(k["name"])]); m+=1
print(f"settings written={m} (index chunks skipped)")
cnt=d1("SELECT count(*) c FROM files")[ "result"][0]["results"][0]["c"]
print(f"D1 files count={cnt} KV files={len(files)} match={cnt==len(files)}")
