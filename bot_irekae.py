"""体験中 → ベーシック の切り替え忘れを防ぐ（10分ごとに実行）

0. 個別コースの子が「朝の会の部屋」に入ったら、体験中を付ける（その日が体験スタート）
1. 体験中の子ごとに「🔄入会きりかえ」へカードを1枚出す
2. スタッフがカードに ✅ を押すと、次の実行で ベーシック＋部屋を見る を付け、体験中を外す
   ❌（未入会）を押すと、体験中を外してカードを閉じる（月曜のお知らせからも消える。個別コースの子も、もう体験中を付け直さない）
   ⏸️（まだ検討中）を押すと、その日から28日間は月曜のお知らせに出さない。28日たったらカードを出し直す
3. 毎週月曜9時に、体験スタートから28日以上たった体験中の子をまとめて知らせる
4. 新しく「保護者」を選んだ人のカードを出し、スタッフが ✅ を押したら個人のお部屋を見えるようにする（自己申告だけでは見せない）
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
PARENT, OPEN_P = "1242739058782900285", "👪 保護者の確認"
WHY = "体験→ベーシック 切り替え"
NO_HEAD = "🚪 未入会"   # ❌ で閉じたカードの書き出し（個別コースの子に体験中を付け直さないための目印）
GUIDE = f"入会 ✅ ／ 未入会 ❌ ／ まだ検討中 ⏸️（{DAYS}日間お知らせに出しません）"
OLD_GUIDE = "入会が決まったら ✅ を押してください"
PAUSE = re.compile(r"\n?⏸️ 検討中：(\d{4}/\d\d/\d\d) までお知らせに出しません[^\n]*")
def plain(e): return e.replace("\ufe0f", "")   # ⏸️ は異体字セレクタの有無がゆれるので外して比べる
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

def open_cards(me, head=OPEN):
    cards, before = {}, ""
    while True:
        page = api("GET", f"/channels/{CARD_CH}/messages?limit=100{before}")
        for m in page:
            hit = re.search(r"<@!?(\d+)>", m["content"])
            if m["author"]["id"] == me and m["content"].startswith(head) and hit: cards.setdefault(hit.group(1), m)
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

    def checked(card, emoji="✅"):
        """カードにその絵文字を押した人（Bot以外）"""
        r = next((r for r in card.get("reactions", []) if plain(r["emoji"]["name"]) == plain(emoji)), None)
        if not r or r["count"] - (1 if r.get("me", True) else 0) <= 0: return []
        return [u for u in api("GET", f"/channels/{CARD_CH}/messages/{card['id']}/reactions/{urllib.parse.quote(r['emoji']['name'])}?limit=100") if not u.get("bot")]
    def react(mid, emojis):
        for e in emojis: do("PUT", f"/channels/{CARD_CH}/messages/{mid}/reactions/{urllib.parse.quote(e)}/@me")
    def post(text, emojis=("✅",)):
        msg = do("POST", f"/channels/{CARD_CH}/messages", {"content": text, **SILENT})
        react(msg["id"], emojis)
        return msg
    def who_name(u): return u.get("global_name") or u["username"]
    declined = set(open_cards(me, NO_HEAD))   # ❌ で未入会にした子

    for uid, card in cards.items():
        m = members.get(uid)
        if not m: close(card, "👋 サーバーを退出しました（元のカード: 体験中）"); continue
        if TRIAL not in m["roles"]: close(card, f"☑️ {name(m)} さん：体験中ではなくなりました"); continue
        who = checked(card)
        if who:
            add(uid, BASIC); add(uid, room)      # 付けてから外す（途中で止まっても何も見えなくならない）
            do("DELETE", f"/guilds/{GID}/members/{uid}/roles/{TRIAL}", None, WHY); m["roles"].remove(TRIAL)
            close(card, f"🎉 {name(m)} さん：ベーシックに切り替えました（{now:%m/%d}・✅ {who_name(who[0])}）"); continue
        no = checked(card, "❌")
        if no:
            do("DELETE", f"/guilds/{GID}/members/{uid}/roles/{TRIAL}", None, "未入会（体験終了）"); m["roles"].remove(TRIAL)
            close(card, f"{NO_HEAD}：{name(m)} さん（<@{uid}>）体験中を外しました（{now:%m/%d}・❌ {who_name(no[0])}）")
            declined.add(uid); continue
        text = card["content"].replace(OLD_GUIDE, GUIDE)
        pz = PAUSE.search(text)
        if pz and datetime.datetime.strptime(pz.group(1), "%Y/%m/%d").date() < now.date():
            # 検討中の期間が終わった → カードを出し直す（⏸️ をもう一度押せるように）
            text = PAUSE.sub("", text).replace("\n（検討中の期間が終わりました）", "") + "\n（検討中の期間が終わりました）"
            do("DELETE", f"/channels/{CARD_CH}/messages/{card['id']}")
            cards[uid] = {**post(text, ("✅", "❌", "⏸️")), "content": text}; continue
        if not pz:
            wait = checked(card, "⏸️")
            if wait:
                text += f"\n⏸️ 検討中：{now.date() + datetime.timedelta(days=DAYS):%Y/%m/%d} までお知らせに出しません（{who_name(wait[0])}）"
        if text != card["content"]:
            do("PATCH", f"/channels/{CARD_CH}/messages/{card['id']}", {"content": text, "allowed_mentions": {"parse": []}}); card["content"] = text
        mine = {plain(r["emoji"]["name"]) for r in card.get("reactions", []) if r.get("me", True)}
        react(card["id"], [e for e in ("❌", "⏸️") if plain(e) not in mine])   # 前からあるカードにも ❌ ⏸️ を足す
    started = set()
    for uid, m in members.items():
        if KOBETSU & set(m["roles"]) and not {TRIAL, BASIC, STAFF} & set(m["roles"]) and uid not in declined and in_asanokai(uid):
            add(uid, TRIAL); started.add(uid)
    late = []
    for uid, m in members.items():
        if BASIC in m["roles"]: add(uid, room)
        if TRIAL not in m["roles"]: continue
        hit = re.search(r"体験スタート (\d{4}/\d\d/\d\d)", cards[uid]["content"]) if uid in cards and uid not in started else None
        since = (now.date() if uid in started else datetime.datetime.strptime(hit.group(1), "%Y/%m/%d").date() if hit
                 else datetime.datetime.fromisoformat(m["joined_at"]).astimezone(JST).date())
        days = (now.date() - since).days
        pz = PAUSE.search(cards[uid]["content"]) if uid in cards else None
        paused = pz and datetime.datetime.strptime(pz.group(1), "%Y/%m/%d").date() >= now.date()
        if days >= DAYS and not paused: late.append((days, name(m)))
        note = "　※個別コースから" if uid in started else ""
        if uid not in cards:
            post(f"{OPEN}：{name(m)} さん（<@{uid}>）{note}\n体験スタート {since:%Y/%m/%d}　{GUIDE}", ("✅", "❌", "⏸️"))
    cards_p = open_cards(me, OPEN_P)
    for uid, card in cards_p.items():
        m = members.get(uid)
        if not m: close(card, "👋 サーバーを退出しました（元のカード: 保護者の確認）")
        elif PARENT not in m["roles"] or room in m["roles"]: close(card, f"☑️ {name(m)} さん：保護者の確認は不要になりました")
        else:
            who = checked(card)
            if who:
                add(uid, room); close(card, f"👪 {name(m)} さん：保護者と確認しました（{now:%m/%d}・✅ {who[0].get('global_name') or who[0]['username']}）")
    for uid, m in members.items():
        if uid not in cards_p and PARENT in m["roles"] and not (KOBETSU | {room, BASIC, TRIAL, STAFF}) & set(m["roles"]):
            post(f"{OPEN_P}：{name(m)} さん（<@{uid}>）\nフォレストの子のおうちの人だと確認できたら ✅ を押してください（個人のお部屋が見えるようになります）")
    if late and now.weekday() == 0 and now.hour == 9 and now.minute < 10:   # 10分ごとの実行で1回だけ
        text = f"<@{NOTIFY}> 体験スタートから{DAYS}日以上たった、体験中の方です。カードに 入会 ✅ ／ 未入会 ❌ ／ まだ検討中 ⏸️ をお願いします。\n" + "\n".join(f"・{n} さん（{d}日）" for d, n in sorted(late, reverse=True))
        do("POST", f"/channels/{CARD_CH}/messages", {"content": text[:1900], "allowed_mentions": {"users": [NOTIFY]}})
    print(f"体験中 {sum(TRIAL in m['roles'] for m in members.values())}人 / {DAYS}日以上 {len(late)}人")

if __name__ == "__main__":
    if not TOKEN: sys.exit("IREKAE_BOT_TOKEN が設定されていません")
    run("--apply" in sys.argv, datetime.datetime.now(JST))
