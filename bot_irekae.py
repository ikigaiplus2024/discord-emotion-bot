"""体験中 → ベーシック の切り替え忘れを防ぐ（10分ごとに実行）

0. 個別コースの子が「朝の会の部屋」に入ったら、体験中を付ける（その日が体験スタート）
1. 体験中の子ごとに「🔄入会きりかえ」へカードを1枚出す
2. スタッフがカードに ✅ を押すと、次の実行で ベーシック＋部屋を見る を付け、体験中を外す
3. 毎週月曜9時に、体験スタートから28日以上たった体験中の子をまとめて知らせる
手でロールを変えた場合も、ベーシックの子には「部屋を見る」を付ける。
`python bot_irekae.py` は確認だけ。実際に動かすときは `--apply` を付ける。

環境変数:
  IREKAE_BOT_TOKEN  「ClaudeCode呼べる君」のトークン（感情Botとは別のもの）
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN = os.getenv("IREKAE_BOT_TOKEN")
GID = "904139078486859776"
TRIAL, BASIC, ROOM_NAME = "1242735784629506152", "1242736155540324414", "部屋を見る"
CARD_CH = "1580893588592533595"
KOBETSU = {"1353932777279721533", "1486918317716537344"}   # 個別遊びコース・個別指導コース
STAFF, ASA_VC = "1173411726058852412", "1167330758927597608"   # スタッフ、🌅朝の会の部屋
NOTIFY = "900958054500147280"   # 週1回のお知らせ先
OPEN, DAYS = "🌱 体験中", 28
WHY = "体験→ベーシック 切り替え"
JST = datetime.timezone(datetime.timedelta(hours=9))
SILENT = {"allowed_mentions": {"parse": []}, "flags": 4096}

def api(method, path, body=None, reason=None):
    h = {"Authorization": "Bot " + TOKEN, "User-Agent": "DiscordBot (https://example.com, 1.0)"}
    if body is not None: h["Content-Type"] = "application/json"
    if reason: h["X-Audit-Log-Reason"] = urllib.request.quote(reason)
    data = None if body is None else json.dumps(body).encode()
    for _ in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    "https://discord.com/api/v10" + path, data=data, headers=h, method=method)) as r:
                b = r.read()
                return json.loads(b) if b else None
        except urllib.error.HTTPError as e:
            t = e.read().decode("utf-8", "replace")
            if e.code == 429:
                time.sleep(json.loads(t).get("retry_after", 2) + .3); continue
            raise RuntimeError(f"{method} {path} -> {e.code} {t}") from None
    raise RuntimeError("rate limited")

def all_members():
    out, after = [], "0"
    while True:
        page = api("GET", f"/guilds/{GID}/members?limit=1000&after={after}")
        out += page
        if len(page) < 1000: return {m["user"]["id"]: m for m in out if not m["user"].get("bot")}
        after = page[-1]["user"]["id"]

def open_cards(me):
    cards, before = {}, ""
    while True:
        page = api("GET", f"/channels/{CARD_CH}/messages?limit=100{before}")
        for m in page:
            hit = re.search(r"<@!?(\d+)>", m["content"])
            if m["author"]["id"] == me and m["content"].startswith(OPEN) and hit: cards.setdefault(hit.group(1), m)
        if len(page) < 100: return cards
        before = f"&before={page[-1]['id']}"

def in_asanokai(uid):
    try: return api("GET", f"/guilds/{GID}/voice-states/{uid}").get("channel_id") == ASA_VC
    except RuntimeError as e:
        if "10065" in str(e): return False      # どのボイス部屋にもいない
        raise

def name(m): return m.get("nick") or m["user"].get("global_name") or m["user"]["username"]

def run(apply, now):
    do = api if apply else (lambda *a: print("  [確認のみ]", a[0], a[1]) or {"id": "0"})
    room = next(r["id"] for r in api("GET", f"/guilds/{GID}/roles") if r["name"] == ROOM_NAME)
    me, members = api("GET", "/users/@me")["id"], all_members()
    cards = open_cards(me)
    def add(uid, role):
        if role not in members[uid]["roles"]:
            do("PUT", f"/guilds/{GID}/members/{uid}/roles/{role}", None, WHY); members[uid]["roles"].append(role)
    def close(card, text): do("PATCH", f"/channels/{CARD_CH}/messages/{card['id']}", {"content": text, "allowed_mentions": {"parse": []}})

    for uid, card in cards.items():
        m = members.get(uid)
        if not m: close(card, "👋 サーバーを退出しました（元のカード: 体験中）"); continue
        if TRIAL not in m["roles"]: close(card, f"☑️ {name(m)} さん：体験中ではなくなりました"); continue
        if any(r["emoji"]["name"] == "✅" and r["count"] > 1 for r in card.get("reactions", [])):
            who = [u for u in api("GET", f"/channels/{CARD_CH}/messages/{card['id']}/reactions/{urllib.parse.quote('✅')}?limit=100") if not u.get("bot")]
            if who:
                add(uid, BASIC); add(uid, room)      # 付けてから外す（途中で止まっても何も見えなくならない）
                do("DELETE", f"/guilds/{GID}/members/{uid}/roles/{TRIAL}", None, WHY); m["roles"].remove(TRIAL)
                close(card, f"🎉 {name(m)} さん：ベーシックに切り替えました（{now:%m/%d}・✅ {who[0].get('global_name') or who[0]['username']}）")
    started = set()
    for uid, m in members.items():
        if KOBETSU & set(m["roles"]) and not {TRIAL, BASIC, STAFF} & set(m["roles"]) and in_asanokai(uid):
            add(uid, TRIAL); started.add(uid)
    late = []
    for uid, m in members.items():
        if BASIC in m["roles"]: add(uid, room)
        if TRIAL not in m["roles"]: continue
        hit = re.search(r"体験スタート (\d{4}/\d\d/\d\d)", cards[uid]["content"]) if uid in cards and uid not in started else None
        since = (now.date() if uid in started else datetime.datetime.strptime(hit.group(1), "%Y/%m/%d").date() if hit
                 else datetime.datetime.fromisoformat(m["joined_at"]).astimezone(JST).date())
        days = (now.date() - since).days
        if days >= DAYS: late.append((days, name(m)))
        note = "　※個別コースから" if uid in started else ""
        if uid not in cards:
            msg = do("POST", f"/channels/{CARD_CH}/messages", {"content": f"{OPEN}：{name(m)} さん（<@{uid}>）{note}\n体験スタート {since:%Y/%m/%d}　入会が決まったら ✅ を押してください", **SILENT})
            do("PUT", f"/channels/{CARD_CH}/messages/{msg['id']}/reactions/{urllib.parse.quote('✅')}/@me")
    if late and now.weekday() == 0 and now.hour == 9 and now.minute < 10:   # 10分ごとの実行で1回だけ
        text = f"<@{NOTIFY}> 体験スタートから{DAYS}日以上たった、体験中の方です。入会済みならカードに ✅ をお願いします。\n" + "\n".join(f"・{n} さん（{d}日）" for d, n in sorted(late, reverse=True))
        do("POST", f"/channels/{CARD_CH}/messages", {"content": text[:1900], "allowed_mentions": {"users": [NOTIFY]}})
    print(f"体験中 {sum(TRIAL in m['roles'] for m in members.values())}人 / {DAYS}日以上 {len(late)}人")

if __name__ == "__main__":
    if not TOKEN: sys.exit("IREKAE_BOT_TOKEN が設定されていません")
    run("--apply" in sys.argv, datetime.datetime.now(JST))
