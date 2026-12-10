"""Analyze sampled work comments for reports, AI input and dashboard views."""

import json
from collections import Counter

from comment_analysis import classify_comments, compile_topics, hot_words
from input_values import cut
from work_references import note_key


# 通用主题：按「评论的人想干什么」分，不挑视频内容。「我的关心点」那套是按自己作品调的，界面上可以切。
VC_TOPICS = [
    {"name": "求教程 · 怎么做", "words": ["怎么做", "怎么弄", "怎么用", "怎么操作", "怎么学", "怎么开始", "怎么入门",
                                       "怎么搞", "怎么玩", "怎么实现", "具体怎么", "如何", "教程", "步骤", "教教",
                                       "教一下", "教下", "求教", "求带", "带带我", "想学", "小白", "新手", "零基础",
                                       "入门", "从哪开始", "从哪里开始", "哪里学", "能教", "手把手", "不会用", "不会做",
                                       "学不会", "看不懂", "听不懂", "没看懂", "没听懂", "咋做", "咋弄", "咋用", "咋学",
                                       "实操", "演示一下", "怎么办", "怎么解决"]},
    {"name": "问价格 · 要花多少", "words": ["多少钱", "收费", "免费", "付费", "价格", "太贵", "好贵", "很贵", "贵不贵",
                                         "有点贵", "便宜", "成本", "会员", "订阅", "充值", "积分", "token", "算力",
                                         "花钱", "烧钱", "要钱", "月费", "年费", "买不起", "用不起"]},
    {"name": "要资源 · 问工具名", "words": ["链接", "网址", "什么软件", "啥软件", "哪个软件", "什么工具", "啥工具",
                                         "哪个工具", "什么app", "哪个app", "什么模型", "哪个模型", "用的什么", "用的啥",
                                         "用什么", "叫什么", "提示词", "模板", "资料", "求分享", "分享一下", "发我",
                                         "发一下", "私我", "求链接", "求资源", "蹲", "同求", "怎么下载", "在哪下",
                                         "哪里下载", "安装包", "源码", "工作流", "插件"]},
    {"name": "能不能赚钱 · 变现", "words": ["变现", "赚钱", "挣钱", "搞钱", "收入", "收益", "月入", "年入", "副业", "接单",
                                         "带货", "回本", "盈利", "赚到", "能赚", "赚不到", "不赚钱", "商业模式", "客户",
                                         "订单", "创业"]},
    {"name": "担心 · 焦虑", "words": ["焦虑", "担心", "害怕", "淘汰", "失业", "取代", "替代", "饭碗", "裁员", "来不及",
                                     "太晚", "晚了", "迷茫", "打工人", "牛马", "跟不上", "没机会", "内卷",
                                     "危机"]},
    {"name": "质疑 · 不信", "words": ["骗", "割韭菜", "韭菜", "智商税", "卖课", "广告", "广子", "恰饭", "假的", "不信",
                                     "吹牛", "别吹", "吹得", "忽悠", "套路", "没用", "有啥用", "有什么用", "扯淡", "瞎扯",
                                     "贩卖焦虑", "噱头", "营销号", "标题党", "不现实", "想多了", "画饼", "离谱", "不靠谱",
                                     "夸大", "鸡汤", "正确的废话", "等于没说", "没干货", "废话", "太水"]},
    {"name": "共鸣 · 讲自己经历", "words": ["我也是", "我就是", "我们公司", "我自己", "我现在", "我已经", "我在用", "我用了",
                                         "我用的", "我也用", "我也在", "我做了", "我做的", "我之前", "我去年", "我今年", "本人", "亲测", "试过", "用过", "用了",
                                         "深有体会", "太真实", "扎心", "同感", "说到心坎", "感同身受", "确实是这样",
                                         "说的就是我", "我身边", "我朋友", "我同事", "我老板"]},
    {"name": "夸赞 · 认可", "words": ["厉害", "牛逼", "牛批", "太牛", "真牛", "牛啊", "nb", "太强", "干货", "很有用",
                                     "真有用", "太有用", "学到了", "受益", "讲得好", "说得好", "讲的好", "说的好", "讲得真好", "讲得太好",
                                     "清晰", "通透", "醍醐灌顶", "感谢", "谢谢", "支持", "优秀", "佩服", "太棒", "真棒",
                                     "很棒", "收藏了", "关注了", "有道理", "说得对", "说的对", "精彩", "赞同"]},
    {"name": "催更 · 想看更多", "words": ["催更", "更新", "下一期", "下期", "出一期", "再出", "多出", "多讲", "讲讲",
                                       "展开讲", "详细讲", "细说", "期待", "等更新", "继续", "能不能讲", "想看", "想听",
                                       "出个", "系列", "后续", "第二期", "下集"]},
    {"name": "合作 · 打广告", "words": ["合作", "商务", "加v", "加微", "vx", "微信", "私信我", "联系我", "代理", "招人",
                                       "招聘", "推广", "引流", "看我主页", "我主页", "主页有", "找我"]},
]
VC_SETS = {"general": "通用视角", "mine": "我的关心点"}
_VC_COMP = compile_topics(VC_TOPICS)


def comment_pool(comments, author, *, topics=None, timed=True):
    """把快照里的评论打标签：沿用自己作品那套规则（纯表情 / 疑似批量），主题换成指定的那套，提问按严的判。"""
    rows = [{"cid": c["cid"], "text": c["text"], "digg": c["digg"], "ctime": c["ctime"], "nick": c["nick"], "avatar": "",
             "is_me": 1 if (author and c["nick"] == author) else 0, "first_seen": 0, "uid": c.get("u") or "",
             "item_id": ""} for c in comments]
    comp = compile_topics(topics) if topics is not None else _VC_COMP
    items = classify_comments(rows, 0, {}, set(), comp, strict_questions=True, detect_bursts=timed)
    skipped = {"emoji": 0, "batchy": 0, "author": 0}
    pool = []
    for c in items:
        if c["is_me"]:
            skipped["author"] += 1
        elif c["emoji_only"]:
            skipped["emoji"] += 1
        elif c["batchy"]:
            skipped["batchy"] += 1
        else:
            pool.append(c)
    pool.sort(key=lambda c: (-c["digg"], -c["ctime"]))
    return pool, skipped


def snapshot_pool(snap, *, topics=None):
    timed = not note_key(snap["link"] if "link" in snap.keys() else "")
    return comment_pool(json.loads(snap["data"] or "[]"), snap["author"], topics=topics, timed=timed)


def analyze(snap, *, topics=None, full=True):
    """一份快照的关键词分析。所有数字都是数出来的；一句话结论是拿这些数字套模板拼的。"""
    pool, skipped = snapshot_pool(snap, topics=topics)
    which = "mine" if topics is not None else "general"
    definitions = VC_TOPICS if topics is None else topics
    who = lambda c: c["_uid"] or ("昵称:" + c["nick"])  # noqa: E731
    n = len(pool)
    names = [t["name"] for t in definitions]
    words = {t["name"]: t["words"] for t in definitions}
    topics = []
    for name in names:
        hits = [c for c in pool if name in c["topics"]]
        if not hits:
            continue
        topics.append({"name": name, "n": len(hits), "share": round(len(hits) * 100 / n) if n else 0,
                       "likes": sum(c["digg"] for c in hits), "questions": sum(1 for c in hits if c["is_q"]),
                       "people": len({who(c) for c in hits}), "words": words[name],
                       "top": {"text": hits[0]["text"], "digg": hits[0]["digg"]}})
    topics.sort(key=lambda t: (-t["n"], -t["likes"]))
    qs = [c for c in pool if c["is_q"]]
    asked = Counter(t for c in qs for t in c["topics"]).most_common(1)
    out = {"set": which, "set_name": VC_SETS[which], "n": n, "people": len({who(c) for c in pool}),
           "questions_n": len(qs), "skipped": skipped, "untagged": sum(1 for c in pool if not c["topics"]),
           "topics": topics}
    if not full:
        return out
    slim = lambda c: {"cid": c["cid"], "text": c["text"], "digg": c["digg"], "ctime": c["ctime"], "nick": c["nick"],  # noqa: E731
                      "is_q": c["is_q"], "topics": c["topics"]}
    # 作者的名字、标题里本来就有的词不算：要看的是观众自己带进来的词
    hw = hot_words([(c["text"], c["digg"]) for c in pool], skip=(snap["author"] or "") + " " + (snap["title"] or ""))
    parts = [f"共分析 {n} 条有内容的评论（{out['people']} 个人）。"] if n else ["这条视频还没有可以分析的评论。"]
    if topics:
        t1 = topics[0]
        parts.append(f"最多人在聊「{t1['name']}」（{t1['n']} 条，占 {t1['share']}%）"
                     + (f"，其次是「{topics[1]['name']}」（{topics[1]['n']} 条）。" if len(topics) > 1 else "。"))
    elif n:
        parts.append("没有哪个主题特别集中。")
    if qs:
        parts.append(f"提问有 {len(qs)} 条" + (f"，问得最多的是「{asked[0][0]}」这一类（{asked[0][1]} 条）" if asked else "")
                     + f"；点赞最高的提问是「{cut(qs[0]['text'], 40)}」（{qs[0]['digg']} 赞）。")
    if hw:
        parts.append("高频词：" + "、".join(w["w"] for w in hw[:5]) + "。")
    out.update(words=hw, questions=[slim(c) for c in qs[:10]], top=[slim(c) for c in pool[:10]],
               comments=[slim(c) for c in pool], asked=asked[0][0] if asked else None, summary="".join(parts))
    return out
