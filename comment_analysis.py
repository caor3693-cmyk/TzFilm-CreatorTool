"""Comment classification and text analysis, independent of platform I/O and storage."""

import bisect
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache


Q_RE = re.compile(r"[?？]|怎么|怎样|如何|多少|哪里|哪儿|哪个|哪些|什么|啥|能不能|能否|可不可以|可以吗|是不是|有没有|"
                  r"收费|请问|求教|吗(?=$|[\s\[!！。.~～,，])")
EMO_RE = re.compile(r"\[[^\[\]]{1,8}\]")
AT_RE = re.compile(r"@[^\s:：]+[:：]?")
URL_RE = re.compile(r"https?://\S+")

DEFAULT_TOPICS = [
    {"name": "钱和积分", "words": ["收费", "多少钱", "价格", "贵", "便宜", "成本", "积分", "清零", "过期", "延期", "充值",
                                "充钱", "会员", "年卡", "季卡", "月卡", "token", "算力", "星光", "免费", "烧钱", "省钱",
                                "预算", "划算", "付费", "花钱", "块钱", "羊毛", "回收"]},
    {"name": "变现", "words": ["变现", "赚钱", "挣钱", "收益", "收入", "提现", "橱窗", "带货", "接单", "副业", "回本",
                              "搞钱", "盈利", "赚翻", "赚到钱"]},
    {"name": "怎么做 · 入口在哪", "words": ["怎么做", "怎么弄", "怎么用", "怎么操作", "怎么报", "怎么进", "怎么搞",
                                        "怎么剪", "怎么把", "怎么能", "怎么得到", "咋做", "咋弄", "咋参与", "咋找",
                                        "咋报", "教程", "步骤", "入口", "在哪", "在那里", "哪里报名", "哪里领", "哪里下",
                                        "哪里找", "找不到", "没找到", "搜不到", "怎么下载", "下载", "安装", "网页版",
                                        "提示词", "工作流", "什么软件", "啥软件", "什么工具", "用的什么", "报名"]},
    {"name": "想跟着学", "words": ["课", "拜师", "收徒", "带带", "想学", "学习一下", "系统学", "系统性", "出一期",
                                "出个教程", "能教", "教学", "求教", "求带", "小白", "新手", "上手", "不会啊", "不会做",
                                "不会用", "不会弄", "不太会", "虽然不会", "学不会", "听不懂", "看不懂", "没听明白",
                                "难学", "不好学", "指点"]},
    {"name": "合规和版权", "words": ["ai标识", "标识", "版权", "授权", "侵权", "肖像", "违规", "限流", "封号", "起诉",
                                  "审核", "举报", "合规", "违法"]},
    {"name": "工具和效果", "words": ["哪个好", "哪个更", "对比", "区别", "平替", "替代", "好用", "效果", "画质",
                                  "一致性", "模型", "480p", "逼真", "差很多", "差挺远"]},
    {"name": "质疑和吐槽", "words": ["广子", "恰饭", "打广告", "韭菜", "套路", "骗", "偷钱", "pua", "有啥用", "没啥用",
                                  "没什么用", "没法", "鸡肋", "没有对比价值", "坑", "智商税", "不平等", "怨种", "劝退",
                                  "玩不起", "还有理", "什么道理", "丑"]},
]


def compile_topics(topics):
    """根据主题内容复用编译结果。主题更改后自然获得一份新结果。"""
    return _compile_topics(json.dumps(topics, ensure_ascii=False, sort_keys=True))


@lru_cache(maxsize=8)
def _compile_topics(serialized):
    comp = []
    for t in json.loads(serialized):
        ws = sorted({str(w).strip().lower() for w in t.get("words") or [] if str(w).strip()}, key=len, reverse=True)
        if ws:
            comp.append((t["name"], re.compile("|".join(re.escape(w) for w in ws))))
    return tuple(comp)


def classify_comments(rows, seen, my_map, follows, patterns, *, strict_questions=False, detect_bursts=True):
    """提问 / 新 / 纯表情 / 疑似批量 / 已回复 / 主题。疑似批量 = 6 分钟内扎堆、0 赞、无表情、10 字以上的那种。"""
    out, cand = [], []
    for r in rows:
        t = r["text"] or ""
        plain = EMO_RE.sub("", t).strip()
        emoji_only = not re.sub(r"[\s\W_]+", "", plain)
        low = AT_RE.sub("", plain).lower()
        it = {"cid": r["cid"], "text": t, "digg": r["digg"] or 0, "ctime": r["ctime"] or 0, "nick": r["nick"] or "",
              "avatar": r["avatar"] or "", "is_me": bool(r["is_me"]), "is_new": (r["first_seen"] or 0) > (seen or 0),
              "is_q": not r["is_me"] and (is_ask(t) if strict_questions else bool(Q_RE.search(plain))), "emoji_only": emoji_only,
              "my_reply": my_map.get(r["cid"]), "followup": r["cid"] in follows, "batchy": False,
              "topics": [] if (emoji_only or r["is_me"]) else [name for name, rx in patterns if rx.search(low)],
              "fan": None, "_uid": r["uid"] or "", "_item": r["item_id"]}
        out.append(it)
        if (detect_bursts and not it["digg"] and not it["my_reply"] and not emoji_only and "[" not in t and len(plain) >= 10
                and not t.startswith("@") and not it["is_me"]):
            cand.append(it)
    cand.sort(key=lambda i: i["ctime"])
    times = [i["ctime"] for i in cand]
    for it in cand:
        if bisect.bisect_right(times, it["ctime"] + 360) - bisect.bisect_left(times, it["ctime"] - 360) >= 6:
            it["batchy"] = True
    return out


def mark_regulars(by_item):
    """给有可靠跨作品身份的常客打标签，旧数据可按昵称识别。"""
    nick_uid = {}
    for items in by_item.values():
        for c in items:
            if c["_uid"] and c["nick"]:
                nick_uid.setdefault(c["nick"], c["_uid"])
    people = {}
    for iid, items in by_item.items():
        for c in items:
            c["_who"] = c["_uid"] or nick_uid.get(c["nick"]) or ("昵称:" + c["nick"])
            if c["is_me"] or c["batchy"]:
                continue
            p = people.setdefault(c["_who"], {"works": set(), "n": 0})
            p["works"].add(iid)
            p["n"] += 1
    for items in by_item.values():
        for c in items:
            p = people.get(c["_who"])
            if p and len(p["works"]) >= 2 and not c["is_me"]:
                c["fan"] = {"works": len(p["works"]), "n": p["n"]}


def public_comment(c):
    """发给网页前去掉内部字段（下划线开头的，比如用户 ID）。"""
    return {k: v for k, v in c.items() if not k.startswith("_")}


# ---- 热词：不装分词库，靠统计 2–5 个字的片段
SEG_RE = re.compile(r"[a-z][a-z0-9+#.\-]*[a-z0-9+#]|[a-z]|[一-鿿\d]+")
HW_HARD = set("的了是我你他她它这那吗呢吧啊呀哦嗯嘛么着就都也很还和在有个们0123456789")   # 词里出现这些字，多半是切歪了
HW_HEAD = HW_HARD | set("与或而被把给让对从向为以于之其只又再才啥谁哪怎什太真最更挺蛮超好没不要会能可想去来说看到得过谢")
HW_TAIL = HW_HARD | set("与或而被把给让对从向为以于之其只又再才啥谁哪怎什太真最更挺蛮超没不要会能可想去来说到得过里上下中后前时")
HW_STOP = set("""一个 一下 一些 一点 一样 一直 一定 一起 第一 可以 就是 还是 但是 所以 因为 如果 虽然 然后 而且 或者 不是 不要
不能 不过 不到 不了 没有 什么 怎么 为什么 自己 现在 时候 已经 知道 觉得 感觉 真的 确实 其实 可能 应该 需要 东西 这样 那样
这种 这些 那些 有点 出来 起来 下来 时间 今天 明天 昨天 大家 别人 人家 咱们 这么 那么 多少 哈哈 哈哈哈 哈哈哈哈 感谢 分享
视频 评论 博主 主播 作者 老师 点赞 关注 收藏 转发 一条 两个 几个 这里 那里 哪里 如何 能否 是否 比较 非常 特别 直接 开始
之后 之前 以后 以前 的话 来说 看看 试试 想想 说说 问问 喜欢 支持 加油 厉害 不错 很好 太好 好的 好了 可是 只是 只有 还有
就像 一种 一次 一年 很多 更多 最后 终于 肯定 当然 完全 根本 到底 竟然 居然 本来 原来 结果 目前 最近 刚刚 马上 正在 一边
感谢分享 感谢主播 主播分享 学习了 涨知识 长知识 容易 内容 问题 意思 地方 方面 情况 部分 事情 一般 而已 反正 甚至 毕竟
讲解 讲得 说得 讲的 说的 评论区 这期 这条 一期""".split())
HW_LATIN_STOP = set("the and for you with this that are not but can from was have has will your all one out get like just "
                    "what how why who".split())


def clean_text(t):
    return URL_RE.sub(" ", AT_RE.sub(" ", EMO_RE.sub(" ", t or ""))).lower()


def hot_words(items, top=18, skip=""):
    """items: [(评论正文, 点赞数)]。返回 [{w, n, likes}]，n 是提到这个词的评论数。
    办法：数所有 2–5 个字的片段，留下「前后搭配都够杂」的（说明它是个独立的词，不是更长的词的一截），
    再去掉被更长的词盖住的短片段。英文 / 拼音按整个词算。"""
    df, likes, cnt, uni = Counter(), Counter(), Counter(), Counter()
    left, right = defaultdict(Counter), defaultdict(Counter)
    ndocs = edge = 0
    for text, digg in items:
        segs = SEG_RE.findall(clean_text(text))
        if not segs:
            continue
        ndocs += 1
        seen = set()
        for s in segs:
            if "a" <= s[0] <= "z":
                if len(s) >= 2 and s not in HW_LATIN_STOP:
                    seen.add(s)
            elif not s.isdigit():
                for ch in s:
                    uni[ch] += 1
                size = len(s)
                for n in (2, 3, 4, 5):
                    for i in range(size - n + 1):
                        g = s[i:i + n]
                        cnt[g] += 1
                        seen.add(g)
                        edge += 1          # 句子边界每次都算一个新邻居
                        left[g][s[i - 1] if i else edge] += 1
                        right[g][s[i + n] if i + n < size else edge] += 1
        for g in seen:
            df[g] += 1
            likes[g] += digg
    min_df = 2 if ndocs < 40 else 3 if ndocs < 150 else 4

    def free(side, g):
        c = side[g]
        return len(c) >= 3 and max(c.values()) / sum(c.values()) <= 0.7

    def glued(g):
        worst = 1.0
        for k in range(1, len(g)):
            a, b = g[:k], g[k:]
            ca = uni[a] if len(a) == 1 else cnt[a]
            cb = uni[b] if len(b) == 1 else cnt[b]
            worst = min(worst, cnt[g] / max(1, min(ca, cb)))
        return worst >= 0.15

    cand = []
    for g, n in df.items():
        if n < min_df or g in HW_STOP:
            continue
        if not ("a" <= g[0] <= "z"):
            if g[0] in HW_HEAD or g[-1] in HW_TAIL or len(set(g)) == 1 or any(ch in HW_HARD for ch in g):
                continue
            if not (free(left, g) and free(right, g) and glued(g)):
                continue
        cand.append(g)
    cand.sort(key=lambda g: (-len(g), -df[g]))
    drop = set()
    for i, big in enumerate(cand):       # 短的几乎只出现在长的里面 → 只留长的
        if big in drop:
            continue
        for small in cand[i + 1:]:
            if len(small) < len(big) and small in big and df[big] >= 0.75 * df[small]:
                drop.add(small)
    for big in cand:                     # 长的只是「常见词 + 顺手带上的字」→ 只留短的
        if big in drop:
            continue
        if any(sm not in drop and len(sm) < len(big) and sm in big and df[sm] >= 2.5 * df[big] for sm in cand):
            drop.add(big)
    skip = (skip or "").lower()   # 作者的名字：评论里喊名字不算关心点
    out = sorted((g for g in cand if g not in drop and g not in skip), key=lambda g: (-df[g], -likes[g], -len(g), g))
    return [{"w": g, "n": df[g], "likes": likes[g]} for g in out[:top]]


# 别人视频下的「提问」判得严一点：要有问号、句尾语气词，或者明确在求助。
# （自己作品下的判得松，是怕漏回；这里是要看「大家在问什么」，混进陈述句就没意义了。）
ASK_RE = re.compile(r"[?？]|(?:吗|呢|么|嘛)$|请问|求教|求带|能不能|能否|可不可以|可以吗|有没有|是不是|怎么办|为什么|为啥|在哪|多少钱|"
                    r"哪里(?:下|买|找|学|看|有)|(?:怎么|如何|咋)[^，,。！!]{1,10}$|"
                    r"什么(?:软件|工具|配置|电脑|价位|模型|app)|哪个(?:好|软件|工具|模型)|教程吗|出一期|教一下|教教")


def is_ask(text):
    t = re.sub(r"[\s\W_]+$", "", EMO_RE.sub("", text or "").strip())
    return bool(ASK_RE.search(t))
